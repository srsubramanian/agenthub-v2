"""The agent contract: what one agent is, what wakes it and what it is allowed to do.

One :class:`AgentSpec` per agent lives in ``teamhub_agents/specs/<agent>.py``. The registry, the
event routes and the schedules are built from the specs, and the dispatcher refuses a card or a
review the spec does not allow. So a spec is the permission, not a description of it, and widening
one is always a diff in one reviewed file. Design: ``docs/specialist-agents.md``.
"""

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from teamhub_shared.approvers import ROUTES
from teamhub_shared.consults import QUESTIONS, Question
from teamhub_shared.models import (
    HUB_ONLY_EVENTS,
    AgentName,
    Area,
    Card,
    CardKind,
    EventType,
    HubEvent,
    ReviewRequest,
)
from teamhub_shared.tools import CATALOG, ToolSpec  # noqa: E402

PACKAGE = Path(__file__).parent
EVALS = PACKAGE.parents[1] / "evals"
MIN_SCENARIOS = 5

Kind = Literal["specialist", "orchestrator"]
Status = Literal["off", "shadow", "live"]


@dataclass(frozen=True)
class Route:
    """An event route: which events wake the agent, and on which thread. Pure: looks only at
    the event."""

    name: str
    agent: AgentName | None  # None: the event names the agent (ReviewDecided)
    types: frozenset[EventType]
    when: Callable[[HubEvent], bool]
    thread: Callable[[HubEvent], str]  # meaningful: change ticket, incident or run ID


@dataclass(frozen=True)
class ReviewRule:
    """A state change the agent may draft for a person. It never executes or approves it."""

    action: str
    approver: str  # in words: which named person approves, e.g. "the change's approver"


@dataclass(frozen=True)
class AgentSpec:
    name: AgentName
    kind: Kind
    version: str  # bump when rules, prompt or permissions change; stamped on audit records
    status: Status  # off: routed wakes are audited as wake.skipped
    thread_kind: str  # what one thread is about: change, alert, incident, run, briefing
    build: Callable[..., Any] | None = None  # build_graph(ctx: AgentContext) -> StateGraph
    owner: str | None = None  # hub user who answers for this agent; None = the default approver
    routes: tuple[Route, ...] = ()
    schedules: tuple[str, ...] = ()  # EventBridge cron or rate expressions (UTC)
    tools: tuple[str, ...] = ()  # hub tool names it may call (teamhub_shared.tools.CATALOG)
    asks: tuple[str, ...] = ()  # questions it may ask (teamhub_shared.consults.QUESTIONS)
    # question name -> answer(tools, request, thread_id): read-only, deterministic, asks nobody
    answers: Mapping[str, Callable[..., Any]] = field(default_factory=dict)
    emits: tuple[EventType, ...] = ()  # hub-only events its rules may emit
    # waking event type -> event the dispatcher (not the agent) publishes once the card is posted
    announces: Mapping[EventType, EventType] = field(default_factory=dict)
    card_kinds: tuple[CardKind, ...] = ()
    areas: tuple[Area | None, ...] = ()  # None: a card with no area (the briefing)
    reviews: tuple[ReviewRule, ...] = ()
    investigate: bool = False
    investigate_tools: tuple[str, ...] = ()
    prompt: str | None = None  # file in prompts/
    eval: str | None = None  # file in services/agents/evals/

    def permissions(self) -> dict[str, Any]:
        """Everything the spec allows, in a stable shape (for the digest and ``spec.loaded``)."""
        return {
            "kind": self.kind,
            "routes": sorted(r.name for r in self.routes),
            "schedules": sorted(self.schedules),
            "tools": sorted(self.tools),
            "asks": sorted(self.asks),
            "answers": sorted(self.answers),
            "emits": sorted(t.value for t in self.emits),
            "announces": sorted(t.value for t in self.announces.values()),
            "card_kinds": sorted(k.value for k in self.card_kinds),
            "areas": sorted(a.value if a else "" for a in self.areas),
            "reviews": sorted(r.action for r in self.reviews),
            "investigate_tools": sorted(self.investigate_tools) if self.investigate else [],
        }

    def digest(self) -> str:
        raw = json.dumps(self.permissions(), sort_keys=True).encode()
        return hashlib.sha256(raw).hexdigest()[:16]


class SpecViolation(Exception):
    """An agent tried something its spec does not allow. Nothing is posted."""


def card_problem(spec: AgentSpec, card: Card) -> str | None:
    if card.agent != spec.name:
        return f"card is signed {card.agent.value!r}"
    if card.kind not in spec.card_kinds:
        return f"card kind {card.kind.value!r} is not in the spec"
    if card.area not in spec.areas:
        return f"area {card.area.value if card.area else None!r} is not in the spec"
    return None


def emit_problem(spec: AgentSpec, event_type: str) -> str | None:
    if event_type not in {t.value for t in spec.emits}:
        return f"emitting {event_type!r} is not in the spec"
    return None


def review_problem(spec: AgentSpec, request: ReviewRequest) -> str | None:
    if request.action not in {r.action for r in spec.reviews}:
        return f"review action {request.action!r} is not in the spec"
    if request.approver in {a.value for a in AgentName}:
        return "the approver is an agent, not a person"
    role = ROUTES.get(request.action)
    if role is not None and request.approver_role != role.value:
        return (
            f"review {request.action!r} must go to the {role.value}, not {request.approver_role!r}"
        )
    return None


def _scenarios(path: Path) -> int:
    return len(re.findall(r"^\s*- name:", path.read_text(), flags=re.MULTILINE))


def check_specs(
    specs: Iterable[AgentSpec],
    catalog: Mapping[str, ToolSpec] | None = None,
    questions: Mapping[str, Question] | None = None,
) -> list[str]:
    """Every way the specs break the contract. Empty means good; CI and the worker both check."""
    specs = list(specs)
    catalog = CATALOG if catalog is None else catalog
    questions = QUESTIONS if questions is None else questions
    agents = {a.value for a in AgentName}
    problems: list[str] = []

    def bad(spec: AgentSpec, what: str) -> None:
        problems.append(f"{spec.name.value}: {what}")

    for tool in catalog.values():
        if tool.mcp is None:
            continue
        if not tool.read_only:
            problems.append(f"catalog: {tool.name} maps an MCP tool that is not read-only")
        if not re.fullmatch(r"[0-9a-f]{64}", tool.mcp.pin):
            problems.append(f"catalog: {tool.name} maps an MCP tool without a pin")
    names = [s.name for s in specs]
    for name in {n for n in names if names.count(n) > 1}:
        problems.append(f"{name.value}: more than one spec")
    answered = {q for s in specs for q in s.answers}
    drafts: dict[tuple[str, str], AgentName] = {}
    route_names: set[str] = set()
    for s in specs:
        if s.owner in agents:
            bad(s, "owner is an agent, not a person")
        if not re.fullmatch(r"\d+\.\d+\.\d+", s.version):
            bad(s, f"version {s.version!r} is not MAJOR.MINOR.PATCH")
        if s.kind == "orchestrator":
            if s.tools or s.investigate_tools:
                bad(s, "an orchestrator has no tools; it asks specialists")
            if s.emits:
                bad(s, "an orchestrator emits no events")
            if s.answers:
                bad(s, "an orchestrator answers no questions")
        for tool in s.tools:
            if tool not in catalog:
                bad(s, f"tool {tool!r} is not in the catalog")
            elif not catalog[tool].read_only:
                bad(s, f"tool {tool!r} is not read-only")
        if s.investigate_tools and not s.investigate:
            bad(s, "investigate_tools set while investigate is off")
        if s.investigate and not (s.asks if s.kind == "orchestrator" else s.investigate_tools):
            bad(s, "investigate is on with nothing to look at")
        if not set(s.investigate_tools) <= set(s.tools):
            bad(s, "investigate_tools must be a subset of tools")
        for q in s.answers:
            if q not in questions:
                bad(s, f"answers {q!r}, which is not in the question catalog")
            elif questions[q].answered_by != s.name:
                bad(s, f"answers {q!r}, which belongs to {questions[q].answered_by.value}")
        for q in s.asks:
            if q not in questions:
                bad(s, f"asks {q!r}, which is not in the question catalog")
            elif q not in answered:
                bad(s, f"asks {q!r}, which no agent answers")
            if q in s.answers:
                bad(s, f"asks its own question {q!r}")
        for r in s.routes:
            if r.agent != s.name:
                bad(s, f"route {r.name!r} wakes another agent")
            if r.name in route_names:
                bad(s, f"route name {r.name!r} is used twice")
            route_names.add(r.name)
        for rule in s.reviews:
            if rule.approver in agents:
                bad(s, f"review {rule.action!r} names an agent as approver")
            if rule.action not in ROUTES:
                bad(s, f"review {rule.action!r} has no approver route in teamhub_shared.approvers")
            other = drafts.setdefault((rule.action, s.thread_kind), s.name)
            if other != s.name:
                bad(s, f"{other.value} already drafts {rule.action!r} on {s.thread_kind} threads")
        for t in (*s.emits, *s.announces.values()):
            if t not in HUB_ONLY_EVENTS or t == EventType.review_decided:
                bad(s, f"may not emit {t.value}: only hub-only incident events can be emitted")
        if s.status == "off":
            continue
        if s.build is None:
            bad(s, "no graph builder")
        if not s.card_kinds or not s.areas:
            bad(s, "posts cards but lists no card kinds or areas")
        if not s.prompt or not (PACKAGE / "prompts" / s.prompt).is_file():
            bad(s, f"prompt file {s.prompt!r} is missing")
        if not s.eval or not (EVALS / s.eval).is_file():
            bad(s, f"eval file {s.eval!r} is missing")
        elif _scenarios(EVALS / s.eval) < MIN_SCENARIOS:
            bad(s, f"eval {s.eval} has fewer than {MIN_SCENARIOS} scenarios")
    return problems
