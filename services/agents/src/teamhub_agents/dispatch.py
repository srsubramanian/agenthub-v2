"""Turn one hub event into agent wakes: route, dedupe, audit, run, post results.

    event -> routing.route() -> for each wake:
        agent not enabled?        audit wake.skipped
        ledger says seen?         audit wake.duplicate
        else                      audit trigger.received, run the agent's graph on the wake's
                                  thread, post its card, request or withdraw its review

A ``ReviewDecided`` event resumes the paused run of that thread instead of starting a new one.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from teamhub_shared import audit
from teamhub_shared.llm import ClaudeJSON
from teamhub_shared.models import (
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
from teamhub_agents.spec import AgentSpec, SpecViolation, card_problem, review_problem
from teamhub_agents.specs import BY_NAME

log = logging.getLogger(__name__)

ROUTER = "event-router"  # audit actor for routing decisions
HUB_SOURCE = "hub"  # the only source of ReviewDecided: the hub's own review inbox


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
    ) -> None:
        self.specs = BY_NAME if specs is None else specs
        self.runtime = Runtime(self.specs, systems_for, llm, history)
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

    def handle(self, event: HubEvent) -> list[WakeResult]:
        if isinstance(self.runtime.history, MemoryEventHistory):
            self.runtime.history.add(event)  # so agents can read what the hub has seen
        wakes = route(event)
        if not wakes:
            audit.record(ROUTER, "event.unrouted", event.ref, _detail(event))
            return []
        results = []
        for wake in wakes:
            results.append(self._wake(event, wake))
        return results

    def _wake(self, event: HubEvent, wake: Wake) -> WakeResult:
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
            with audit.bind(agent_version=version, cause=event.key), self.runtime.bus.run():
                audit.record(wake.agent, "trigger.received", wake.thread_id, detail)
                if event.type == EventType.review_decided:
                    result = self._resume(event, wake)
                else:
                    result = self._run(event, wake)
        except Exception as exc:
            self.ledger.finish(event.key, wake.agent.value, "failed", repr(exc))
            audit.record(ROUTER, "wake.failed", wake.thread_id, detail | {"error": repr(exc)})
            raise
        self.ledger.finish(event.key, wake.agent.value, "done", result.outcome)
        return result

    def _run(self, event: HubEvent, wake: Wake) -> WakeResult:
        graph = self._graph(wake.agent, event.team)
        config = {"configurable": {"thread_id": wake.thread_id}}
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
        self._allowed(wake, cards, request)
        for card in cards:
            self.outbox.post_card(card)
        if request:
            self.outbox.request_review(
                wake.thread_id, AgentReview(team=event.team, agent=wake.agent, request=request)
            )
            return WakeResult(wake.agent, wake.thread_id, "ran", review=True)
        # A newer run that needs no review supersedes the paused one: withdraw its request.
        self.outbox.withdraw_review(wake.agent, wake.thread_id)
        return WakeResult(wake.agent, wake.thread_id, "ran")

    def _allowed(self, wake: Wake, cards: list, request: ReviewRequest | None) -> None:
        """Refuse the whole run's output if any of it is outside the agent's spec."""
        spec = self.specs.get(wake.agent)
        if spec is None:
            return
        problems = [p for c in cards if (p := card_problem(spec, c))]
        if request and (p := review_problem(spec, request)):
            problems.append(p)
        if problems:
            audit.record(ROUTER, "spec.refused", wake.thread_id, {"why": problems})
            raise SpecViolation(f"{wake.agent.value}: {'; '.join(problems)}")

    def _resume(self, event: HubEvent, wake: Wake) -> WakeResult:
        graph = self._graph(wake.agent, event.team)
        config = {"configurable": {"thread_id": wake.thread_id}}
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
