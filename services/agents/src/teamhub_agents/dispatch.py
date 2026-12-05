"""Turn one hub event into agent wakes: route, dedupe, audit, run, post results.

    event -> routing.route() -> for each wake:
        agent not enabled?        audit wake.skipped
        ledger says seen?         audit wake.duplicate
        else                      take the thread's lease, audit trigger.received, run the
                                  agent's graph on the wake's thread, record its card, review
                                  request or withdrawal and emitted events in the outbox, then
                                  deliver them

A ``ReviewDecided`` event resumes the paused run of that thread instead of starting a new one.

Safe with more than one worker: a thread runs one wake at a time (``leases``), and what a run
produced is kept until delivered (``effects``), so a worker that dies after a run loses nothing.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from teamhub_shared import audit
from teamhub_shared.llm import ClaudeJSON
from teamhub_shared.mcp_source import McpServers
from teamhub_shared.models import (
    HUB_ONLY_EVENTS,
    HUB_SOURCE,
    AgentName,
    AgentReview,
    Card,
    EventType,
    HubEvent,
    ReviewDecision,
    ReviewRequest,
)
from teamhub_shared.tools import EventHistory, MemoryEventHistory

from teamhub_agents.context import Runtime
from teamhub_agents.effects import MAX_ATTEMPTS, Effect, EffectLog, MemoryEffectLog
from teamhub_agents.leases import Leases, MemoryLeases, ThreadBusy, held, lease_key
from teamhub_agents.ledger import WakeLedger
from teamhub_agents.outbox import Outbox
from teamhub_agents.registry import REGISTRY
from teamhub_agents.routing import Wake, route
from teamhub_agents.spec import (
    AgentSpec,
    SpecViolation,
    card_problem,
    emit_problem,
    review_problem,
)
from teamhub_agents.specs import BY_NAME

log = logging.getLogger(__name__)

ROUTER = "event-router"  # audit actor for routing decisions
INTERNAL_EVENTS = HUB_ONLY_EVENTS - {EventType.review_decided}  # made here, never received
MAX_CHAIN = 4  # an outside event may cause at most this many rounds of emitted events
THREAD_WAIT = 30.0  # seconds a wake waits for another worker to finish the same thread
SWEEP_AGE = timedelta(seconds=30)  # effects this old with no delivery were left by a lost run


@dataclass
class WakeResult:
    agent: AgentName
    thread_id: str
    outcome: str  # ran | resumed | stale | refused | duplicate | skipped
    review: bool = False


class Dispatcher:
    def __init__(
        self,
        *,
        systems_for: Callable[[str], Any],
        checkpointer: BaseCheckpointSaver,
        ledger: WakeLedger,
        outbox: Outbox,
        registry: dict[AgentName, Callable] | None = None,
        llm: ClaudeJSON | None = None,
        specs: dict[AgentName, AgentSpec] | None = None,
        history: EventHistory | None = None,
        mcp: McpServers | None = None,
        effects: EffectLog | None = None,
        leases: Leases | None = None,
        thread_wait: float = THREAD_WAIT,
    ) -> None:
        self.specs = BY_NAME if specs is None else specs
        self.runtime = Runtime(self.specs, systems_for, llm, history, mcp)
        self.llm = llm
        self.systems_for = systems_for
        self.checkpointer = checkpointer
        self.ledger = ledger
        self.outbox = outbox
        self.registry = REGISTRY if registry is None else registry
        self.effects = MemoryEffectLog() if effects is None else effects
        self.leases = MemoryLeases() if leases is None else leases
        self.thread_wait = thread_wait
        self._delivering: set[int] = set()  # event effects being handled in this call chain
        self._graphs: dict[tuple[AgentName, str], Any] = {}

    def _graph(self, agent: AgentName, team: str):
        key = (agent, team)
        if key not in self._graphs:
            builder = self.registry[agent]
            self._graphs[key] = builder(self.runtime.context(self.specs[agent], team)).compile(
                checkpointer=self.checkpointer
            )
        return self._graphs[key]

    def handle(self, event: HubEvent, cause: str | None = None, depth: int = 0) -> list[WakeResult]:
        """Wake the agents an event is routed to, then handle the events those runs emitted.

        ``cause`` is the key of the outside event that started the chain. Emitted events carry it
        in their ``raw_id``, so a re-run emits the same event again and the ledger drops it: a
        chain cannot loop. ``MAX_CHAIN`` is a second guard.
        """
        if isinstance(self.runtime.history, MemoryEventHistory):
            self.runtime.history.add(event)  # so agents can read what the hub has seen
        if depth == 0 and event.type in INTERNAL_EVENTS:
            # These are only ever created below, by this dispatcher. One arriving from a queue,
            # a file or the bus is forged, however it is labelled.
            audit.record(ROUTER, "event.refused", event.ref, _detail(event))
            return []
        cause = cause or event.key
        wakes = route(event)
        if not wakes:
            audit.record(ROUTER, "event.unrouted", event.ref, _detail(event))
            return []
        results = [self._wake(event, wake, cause, depth) for wake in wakes]
        # The events those runs emitted wait in the outbox. Handle them now, outside any lease;
        # one that fails stays there and is retried (a redelivery or the sweep).
        for wake, result in zip(wakes, list(results), strict=True):
            if result.outcome != "skipped":
                results.extend(self._deliver_events(event.key, wake.agent.value))
        return results

    def deliver_pending(self, older_than: timedelta = SWEEP_AGE) -> int:
        """Deliver what lost runs left in the outbox (``worker --listen`` calls this between
        polls). A thread another worker holds is left to it. Returns how many were looked at."""
        effects = self.effects.pending(older_than=older_than)
        threads: list[tuple[str, str, str]] = []
        for effect in effects:
            if effect.kind == "event":
                self._deliver_event(effect)
            elif (t := (effect.team, effect.agent, effect.thread_id)) not in threads:
                threads.append(t)
        for team, agent, thread_id in threads:
            key = lease_key(team, agent, thread_id)
            if not self.leases.acquire(key, 0):
                continue
            try:
                self._deliver_thread(team, agent, thread_id)
            finally:
                self.leases.release(key)
        return len(effects)

    def _wake(self, event: HubEvent, wake: Wake, cause: str, depth: int) -> WakeResult:
        detail = _detail(event) | {"agent": wake.agent.value, "route": wake.route}
        if wake.agent not in self.registry:
            audit.record(ROUTER, "wake.skipped", wake.thread_id, detail | {"why": "not enabled"})
            return WakeResult(wake.agent, wake.thread_id, "skipped")
        agent, team = wake.agent.value, event.team
        key = lease_key(team, agent, wake.thread_id)
        if not self.ledger.claim(event.key, agent, wake.thread_id):
            audit.record(ROUTER, "wake.duplicate", wake.thread_id, detail)
            # Finish delivering what an earlier attempt of this wake left, if nobody else is.
            if self.leases.acquire(key, 0):
                try:
                    self._deliver_thread(team, agent, wake.thread_id)
                finally:
                    self.leases.release(key)
            return WakeResult(wake.agent, wake.thread_id, "duplicate")
        spec = self.specs.get(wake.agent)
        try:
            with held(self.leases, key, self.thread_wait):
                # A run lost before delivery: its results land before this run's.
                self._deliver_thread(team, agent, wake.thread_id)
                # Everything this wake writes to the audit log carries the agent's spec version
                # and the event that started the chain.
                version = spec.version if spec else None
                with audit.bind(agent_version=version, cause=cause), self.runtime.bus.run():
                    audit.record(wake.agent, "trigger.received", wake.thread_id, detail)
                    if event.type == EventType.review_decided:
                        result = self._resume(event, wake)
                    else:
                        result = self._run(event, wake, cause, depth)
                # The run is done once its results are in the outbox; delivery is retried.
                self.ledger.finish(event.key, agent, "done", result.outcome)
                self._deliver_thread(team, agent, wake.thread_id)
        except ThreadBusy:
            # Another worker is on this thread. Leave the event for redelivery.
            self.ledger.finish(event.key, agent, "failed", "thread busy")
            audit.record(ROUTER, "wake.busy", wake.thread_id, detail)
            raise
        except Exception as exc:
            self.ledger.finish(event.key, agent, "failed", repr(exc))
            audit.record(ROUTER, "wake.failed", wake.thread_id, detail | {"error": repr(exc)[:300]})
            raise
        return result

    def _run(self, event: HubEvent, wake: Wake, cause: str, depth: int) -> WakeResult:
        graph = self._graph(wake.agent, event.team)
        config = checkpoint_config(event.team, wake.agent, wake.thread_id)
        state = {
            "team": event.team,
            "thread_id": wake.thread_id,
            "event": event.model_dump(mode="json"),
        }
        out = graph.invoke(state, config)
        cards = out.get("cards", [])
        request = None
        if "__interrupt__" in out:
            request = ReviewRequest.model_validate(out["__interrupt__"][0].value)
        own = out.get("emit") or []
        self._allowed(wake, event, cards, request, own)
        spec = self.specs.get(wake.agent)
        emits = [(wake.agent.value, e) for e in own]
        if spec and cards and event.type in spec.announces:
            # The dispatcher, not the agent, says the card is up; it copies the waking event's data.
            announced = {"type": spec.announces[event.type].value, "data": event.data}
            emits.append((ROUTER, announced))
        # Build (and so validate) the follow-up events before anything is recorded. The key is
        # the same for the same cause, so a re-run emits a duplicate and the chain cannot loop.
        cause_id = hashlib.sha256(cause.encode()).hexdigest()[:16]
        follow_ups = [
            (
                actor,
                HubEvent(
                    type=e["type"],
                    source=HUB_SOURCE,
                    raw_id=f"{e['type']}:{wake.thread_id}:{cause_id}",
                    team=event.team,
                    ref=wake.thread_id,
                    occurred_at=datetime.now(UTC),
                    data=e["data"],
                ),
            )
            for actor, e in emits
        ]
        team, thread = event.team, wake.thread_id
        effects = [Effect("card", team, thread, c.model_dump(mode="json")) for c in cards]
        if request:
            review = AgentReview(team=team, agent=wake.agent, request=request)
            effects.append(Effect("review_request", team, thread, review.model_dump(mode="json")))
        else:
            # A newer run that needs no review supersedes the paused one: withdraw its request.
            effects.append(Effect("review_withdraw", team, thread, {"agent": wake.agent.value}))
        for actor, follow_up in follow_ups:
            emitted = {"event": follow_up.key, "type": follow_up.type.value}
            audit.record(actor, "event.emitted", thread, emitted)
            payload = {
                "event": follow_up.model_dump(mode="json"),
                "cause": cause,
                "depth": depth + 1,
            }
            effects.append(Effect("event", team, thread, payload))
        if not self.effects.record(event.key, wake.agent.value, effects):
            # An earlier attempt of this wake recorded its results; those are the ones delivered.
            log.info("wake %s/%s already recorded; keeping the first", event.key, wake.agent.value)
        return WakeResult(wake.agent, wake.thread_id, "ran", review=request is not None)

    def _deliver_thread(self, team: str, agent: str, thread_id: str) -> None:
        """Deliver a thread's cards and reviews in the order recorded. Call with its lease held.
        Stops at the first failure, so nothing lands out of order."""
        for effect in self.effects.pending(thread=(team, agent, thread_id)):
            if effect.kind == "event":
                continue
            try:
                self._apply(effect)
            except Exception as exc:  # noqa: BLE001 - kept in the outbox and retried
                self._delivery_failed(effect, exc)
                return
            self.effects.delivered(effect)

    def _apply(self, effect: Effect) -> None:
        p = effect.payload
        if effect.kind == "card":
            self.outbox.post_card(Card.model_validate(p))
        elif effect.kind == "review_request":
            self.outbox.request_review(effect.thread_id, AgentReview.model_validate(p))
        elif effect.kind == "review_withdraw":
            self.outbox.withdraw_review(AgentName(p["agent"]), effect.thread_id)
        else:
            raise ValueError(f"not a thread effect: {effect.kind}")

    def _deliver_events(self, event_key: str, agent: str) -> list[WakeResult]:
        results: list[WakeResult] = []
        for effect in self.effects.pending(event_key=event_key, agent=agent):
            if effect.kind == "event":
                results.extend(self._deliver_event(effect))
        return results

    def _deliver_event(self, effect: Effect) -> list[WakeResult]:
        if effect.id in self._delivering:
            return []  # already being handled further up this chain
        p = effect.payload
        follow_up = HubEvent.model_validate(p["event"])
        if p["depth"] > MAX_CHAIN:
            audit.record(ROUTER, "event.dropped", follow_up.ref, _detail(follow_up))
            self.effects.delivered(effect)
            return []
        self._delivering.add(effect.id)
        try:
            results = self.handle(follow_up, p["cause"], p["depth"])
        except Exception as exc:  # noqa: BLE001 - kept in the outbox and retried
            self._delivery_failed(effect, exc)
            return []
        finally:
            self._delivering.discard(effect.id)
        self.effects.delivered(effect)
        return results

    def _delivery_failed(self, effect: Effect, exc: Exception) -> None:
        attempts = self.effects.failed(effect, repr(exc))
        action = "effect.abandoned" if attempts >= MAX_ATTEMPTS else "effect.failed"
        log.warning("%s %s for %s: %r", action, effect.kind, effect.thread_id, exc)
        audit.record(
            ROUTER,
            action,
            effect.thread_id,
            {
                "event": effect.event_key,
                "agent": effect.agent,
                "kind": effect.kind,
                "attempts": attempts,
                "error": repr(exc)[:300],
            },
        )

    def _allowed(
        self,
        wake: Wake,
        event: HubEvent,
        cards: list,
        request: ReviewRequest | None,
        emits: list[dict],
    ) -> None:
        """Refuse the whole run's output if any of it is outside the agent's spec."""
        spec = self.specs.get(wake.agent)
        if spec is None:
            return
        problems = [p for c in cards if (p := card_problem(spec, c))]
        if len(cards) > 1:
            problems.append("more than one card for one thread")
        if any(c.thread_id != wake.thread_id or c.team != event.team for c in cards):
            problems.append("a card for another thread or team")
        if request and (p := review_problem(spec, request)):
            problems.append(p)
        problems += [p for e in emits if (p := emit_problem(spec, e.get("type", "")))]
        if problems:
            audit.record(ROUTER, "spec.refused", wake.thread_id, {"why": problems})
            raise SpecViolation(f"{wake.agent.value}: {'; '.join(problems)}")

    def _resume(self, event: HubEvent, wake: Wake) -> WakeResult:
        graph = self._graph(wake.agent, event.team)
        config = checkpoint_config(event.team, wake.agent, wake.thread_id)
        pending = graph.get_state(config).interrupts
        if not pending:
            # A newer run already superseded the review, or the checkpoint is gone.
            audit.record(wake.agent, "review.stale", wake.thread_id, _detail(event))
            return WakeResult(wake.agent, wake.thread_id, "stale")
        d = event.data
        # Agents never approve, and nobody approves by posting an event: resume only on the hub's
        # own decision, by the named approver, for the exact draft this run is paused on. A late
        # decision on an older draft, or one from anywhere else, changes nothing.
        request = ReviewRequest.model_validate(pending[0].value)
        problem = _decision_problem(event, request)
        if problem:
            audit.record(
                ROUTER, "review.refused", wake.thread_id, _detail(event) | {"why": problem}
            )
            return WakeResult(wake.agent, wake.thread_id, "refused")
        decision = ReviewDecision(
            decision=d["decision"],
            reviewer=d["reviewer"],
            comment=d.get("comment"),
            edited_draft=d.get("edited_draft"),
        )
        graph.invoke(Command(resume=decision.model_dump()), config)
        return WakeResult(wake.agent, wake.thread_id, "resumed")


def checkpoint_config(team: str, agent: AgentName, thread_id: str) -> dict[str, Any]:
    """Where one agent's memory of one thread lives.

    Thread IDs come from outside events (a change ticket, an alert ID), so two agents could be
    handed the same one. Keyed by team and agent as well, one agent's run can never overwrite
    another's state or its paused review.
    """
    return {"configurable": {"thread_id": f"{team}:{agent.value}:{thread_id}"}}


def _decision_problem(event: HubEvent, request: ReviewRequest) -> str | None:
    """Why this ``ReviewDecided`` event may not resume the run paused on ``request``."""
    d = event.data
    if event.source != HUB_SOURCE:
        return f"decision came from {event.source!r}, not the hub"
    if d["reviewer"] != request.approver:
        return f"{d['reviewer']} is not the named approver"
    if d["action"] != request.action:
        return f"decision is for {d['action']!r}, the open review is {request.action!r}"
    if d.get("draft") != request.draft:
        return "decision is for a different draft than the one now open"
    return None


def _detail(event: HubEvent) -> dict[str, Any]:
    return {"event": event.key, "type": event.type.value, "source": event.source}
