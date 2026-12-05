"""Turn one hub event into agent wakes: route, dedupe, audit, run, post results.

    event -> routing.route() -> for each wake:
        agent not enabled?        audit wake.skipped
        ledger says seen?         audit wake.duplicate
        else                      audit trigger.received, run the agent's graph on the wake's
                                  thread, post its card, request or withdraw its review

A ``ReviewDecided`` event resumes the paused run of that thread instead of starting a new one.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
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
    EventType,
    HubEvent,
    ReviewDecision,
    ReviewRequest,
)
from teamhub_shared.tools import EventHistory, MemoryEventHistory

from teamhub_agents.context import Runtime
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


@dataclass
class WakeResult:
    agent: AgentName
    thread_id: str
    outcome: str  # ran | resumed | stale | refused | duplicate | skipped | failed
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
    ) -> None:
        self.specs = BY_NAME if specs is None else specs
        self.runtime = Runtime(self.specs, systems_for, llm, history, mcp)
        self.llm = llm
        self.systems_for = systems_for
        self.checkpointer = checkpointer
        self.ledger = ledger
        self.outbox = outbox
        self.registry = REGISTRY if registry is None else registry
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
        results = []
        emitted: list[HubEvent] = []
        for wake in wakes:
            results.append(self._wake(event, wake, cause, emitted))
        try:
            for follow_up in emitted:
                if depth >= MAX_CHAIN:
                    audit.record(ROUTER, "event.dropped", follow_up.ref, _detail(follow_up))
                    continue
                results.extend(self.handle(follow_up, cause, depth + 1))
        except Exception:
            # Emitted events live only in this call. If one of them could not be handled, reopen
            # the wakes that emitted them: the redelivered event runs them again (runs are
            # idempotent), they emit the same keys, and the failed follow-up is retried.
            for result in results[: len(wakes)]:
                if result.outcome == "ran":
                    self.ledger.finish(event.key, result.agent.value, "failed", "follow-up failed")
            raise
        return results

    def _wake(self, event: HubEvent, wake: Wake, cause: str, emitted: list[HubEvent]) -> WakeResult:
        detail = _detail(event) | {"agent": wake.agent.value, "route": wake.route}
        if wake.agent not in self.registry:
            audit.record(ROUTER, "wake.skipped", wake.thread_id, detail | {"why": "not enabled"})
            return WakeResult(wake.agent, wake.thread_id, "skipped")
        if not self.ledger.claim(event.key, wake.agent.value, wake.thread_id):
            audit.record(ROUTER, "wake.duplicate", wake.thread_id, detail)
            return WakeResult(wake.agent, wake.thread_id, "duplicate")
        spec = self.specs.get(wake.agent)
        try:
            # Everything this wake writes to the audit log carries the agent's spec version and
            # the event that started the chain.
            version = spec.version if spec else None
            with audit.bind(agent_version=version, cause=cause), self.runtime.bus.run():
                audit.record(wake.agent, "trigger.received", wake.thread_id, detail)
                if event.type == EventType.review_decided:
                    result = self._resume(event, wake)
                else:
                    result = self._run(event, wake, cause, emitted)
        except Exception as exc:
            self.ledger.finish(event.key, wake.agent.value, "failed", repr(exc))
            audit.record(ROUTER, "wake.failed", wake.thread_id, detail | {"error": repr(exc)[:300]})
            raise
        self.ledger.finish(event.key, wake.agent.value, "done", result.outcome)
        return result

    def _run(self, event: HubEvent, wake: Wake, cause: str, emitted: list[HubEvent]) -> WakeResult:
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
        # Build (and so validate) the follow-up events before anything is posted. The key is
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
        for card in cards:
            self.outbox.post_card(card)
        for actor, follow_up in follow_ups:
            audit.record(
                actor,
                "event.emitted",
                wake.thread_id,
                {"event": follow_up.key, "type": follow_up.type.value},
            )
            emitted.append(follow_up)
        if request:
            self.outbox.request_review(
                wake.thread_id, AgentReview(team=event.team, agent=wake.agent, request=request)
            )
            return WakeResult(wake.agent, wake.thread_id, "ran", review=True)
        # A newer run that needs no review supersedes the paused one: withdraw its request.
        self.outbox.withdraw_review(wake.agent, wake.thread_id)
        return WakeResult(wake.agent, wake.thread_id, "ran")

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
