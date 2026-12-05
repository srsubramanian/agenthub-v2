"""Release agent: watches one change from ticket to production; drafts a release hold for review.

It wakes on events about its change (builds, regression runs, deploys, ticket moves; see
``teamhub_agents.routing``) and on the hourly schedule. Each change is one LangGraph thread, so the
agent remembers what earlier events said: a ``BuildFailed`` at 10:00 and a ``BuildPassed`` at 10:40
are two runs of the same thread, and the card updates in place.

Shows the review pattern: the agent never holds a release itself. It drafts the action and pauses
with interrupt() until a named approver decides. A newer event that clears the problem starts a new
run, which supersedes the paused one; the worker then withdraws the open review.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from teamhub_shared import audit
from teamhub_shared.approvers import approver_for
from teamhub_shared.consults import (
    ChangeSummary,
    DeploySummary,
    PullRequests,
    PullRequestsRequest,
    PullRequestSummary,
    RecentChanges,
    RecentChangesRequest,
)
from teamhub_shared.models import (
    AgentName,
    Area,
    Card,
    CardKind,
    EventType,
    HubEvent,
    ReviewDecision,
    ReviewRequest,
    Source,
)
from teamhub_shared.tools import AgentTools

from teamhub_agents.context import AgentContext
from teamhub_agents.wording import reword

AGENT = AgentName.release
HISTORY = 6  # events shown on the card's timeline


class Signal(TypedDict, total=False):
    """The latest word on one gate, from a connector read or an event."""

    status: str  # passed | failed | succeeded | rolled_back | ...
    ref: str  # run or deploy id
    detail: str
    at: str  # ISO time it happened; older news never overwrites newer


class ReleaseState(TypedDict, total=False):
    team: str
    thread_id: str  # change ticket ID
    event: dict[str, Any] | None  # the HubEvent that woke this run, if any
    # Remembered across runs of the thread (checkpointer):
    signals: dict[str, Signal]  # "build" | "tests" | "deploy" -> latest signal
    ticket_status: str | None  # from TicketMoved events; overrides the connector read
    incident: str | None  # alert ID of an open incident this change is a possible cause of
    history: list[dict[str, str]]  # recent events: at, label, tone
    # Per run:
    change: dict[str, Any] | None
    cards: list[Card]
    review: ReviewRequest | None
    decision: ReviewDecision | None


def _newer(signal: Signal, current: Signal | None) -> bool:
    return current is None or signal["at"] >= current.get("at", "")


def _apply(event: HubEvent) -> tuple[str | None, Signal | None, str, str]:
    """(gate, signal, timeline label, tone) for one event."""
    at = event.occurred_at.astimezone(UTC).isoformat()
    d = event.data
    if event.type in (EventType.build_failed, EventType.build_passed):
        ok = event.type == EventType.build_passed
        detail = f"{d['run_id']} on {d['branch']}" + (
            "" if ok or not d.get("failed_step") else f" ({d['failed_step']})"
        )
        signal = Signal(status="passed" if ok else "failed", ref=d["run_id"], detail=detail, at=at)
        return (
            "build",
            signal,
            f"Build {'passed' if ok else 'failed'}: {detail}",
            ("good" if ok else "bad"),
        )
    if event.type == EventType.test_run_finished:
        ok = d["failed"] == 0
        detail = f"{d['suite']}: {d['failed']} failed, {d['passed']} passed"
        signal = Signal(status="passed" if ok else "failed", ref=d["run_id"], detail=detail, at=at)
        return "tests", signal, f"Tests {d['run_id']}: {detail}", "good" if ok else "bad"
    if event.type == EventType.deploy_finished:
        detail = f"{d['service']} {d['version']} ({d['status'].replace('_', ' ')})"
        signal = Signal(status=d["status"], ref=d["version"], detail=detail, at=at)
        if d["environment"] != "production":
            return None, None, f"Deployed {detail}", "info"
        return (
            "deploy",
            signal,
            f"Deploy {detail}",
            ("good" if d["status"] == "succeeded" else "bad"),
        )
    if event.type == EventType.ticket_moved:
        return None, None, f"{d['key']} moved to {d['to_status']}", "info"
    if event.type == EventType.incident_opened:
        return None, None, f"Linked to incident {d['alert_id']} as a possible cause", "warn"
    if event.type == EventType.incident_closed:
        return None, None, f"Incident {d['alert_id']} closed", "good"
    return None, None, f"{event.type}", "neutral"


def build_graph(ctx: AgentContext):
    llm = ctx.llm

    def gather(state: ReleaseState) -> ReleaseState:
        thread = state["thread_id"]
        changes = [c for c in ctx.tools.call("change.upcoming", thread).items if c.id == thread]
        change = changes[0].model_dump(mode="json") if changes else None
        signals: dict[str, Signal] = dict(state.get("signals") or {})
        history = list(state.get("history") or [])
        ticket_status = state.get("ticket_status")
        incident = state.get("incident")

        runs = []
        if change:
            # Baseline from the CI connector: the latest finished run on the change's branch.
            runs = [
                r
                for r in ctx.tools.call("ci.recent_runs", thread).items
                if r.branch == change["branch"] and r.finished_at and r.status != "running"
            ]
            for run in sorted(runs, key=lambda r: r.finished_at)[-1:]:
                baseline = Signal(
                    status=run.status,
                    ref=run.id,
                    detail=f"{run.id} on {run.branch}",
                    at=run.finished_at.astimezone(UTC).isoformat(),
                )
                if _newer(baseline, signals.get("build")):
                    signals["build"] = baseline

        raw = state.get("event")
        if raw:
            event = HubEvent.model_validate(raw)
            gate, signal, label, tone = _apply(event)
            if gate and signal and _newer(signal, signals.get(gate)):
                signals[gate] = signal
            elif gate:
                label += " (older than what we know; ignored)"
            if event.type == EventType.ticket_moved:
                ticket_status = event.data["to_status"]
            if event.type == EventType.incident_opened:
                incident = event.data["alert_id"]
            elif event.type == EventType.incident_closed:
                incident = None
            at = event.occurred_at.astimezone(UTC).isoformat()
            history = [*history, {"at": at, "label": label, "tone": tone}][-HISTORY:]

        audit.record(
            AGENT,
            "read",
            thread,
            {
                "changes": len(changes),
                "runs": len(runs),
                "event": raw.get("key") if raw else None,
            },
        )
        return {
            "change": change,
            "signals": signals,
            "history": history,
            "ticket_status": ticket_status,
            "incident": incident,
            "event": None,
            "decision": None,
        }

    def decide(state: ReleaseState) -> ReleaseState:
        change = state.get("change")
        if not change:
            return {"cards": [], "review": None}
        signals = state.get("signals") or {}
        status = state.get("ticket_status") or change["status"]
        build, tests, deploy = signals.get("build"), signals.get("tests"), signals.get("deploy")
        branch = change["branch"]
        failing = [s for s in (build, tests) if s and s["status"] == "failed"]
        released = bool(deploy and deploy["status"] == "succeeded")
        approved = status == "approved"
        window = datetime.fromisoformat(change["window_start"])
        hours = max(0, round((window - datetime.now(UTC)).total_seconds() / 3600))
        opens = f"window opens in {hours}h" if hours else "window is open"

        def gate(label: str, s: Signal | None, ok: set[str], missing: str) -> dict:
            if s is None:
                return {"label": label, "status": "pending", "detail": missing}
            state_ = "ok" if s["status"] in ok else "fail"
            return {"label": label, "status": state_, "detail": s.get("detail")}

        gates = [
            {
                "label": "Change approved",
                "status": "ok" if approved else "warn",
                "detail": status,
            },
            gate(f"{branch.capitalize()} green", build, {"passed"}, "no build yet"),
            gate("Regression tests", tests, {"passed"}, "no run yet"),
        ]
        if deploy:
            gate_ = gate("Deployed to production", deploy, {"succeeded"}, "")
            gates.append(gate_)

        name = f"{change['id']} {change['title']}"
        if released:
            kind, urgency = CardKind.live_window, 20
            title, why = f"{name}: released", f"Live in production: {deploy['detail']}"
        elif failing:
            kind, urgency = CardKind.release_slipping, 85
            title = f"{name}: at risk"
            why = f"{'; '.join(s['detail'] for s in failing)}. The {opens}"
        elif not approved:
            kind, urgency = CardKind.go_no_go, 60
            title, why = f"{name}: change is {status}", f"Change ticket is {status}; the {opens}"
        else:
            kind, urgency = CardKind.go_no_go, 50
            title, why = f"{name}: on track", f"Gates are green and the {opens}"

        parts: list[dict[str, Any]] = [
            {"type": "countdown", "label": "Window opens", "at": change["window_start"]},
            {"type": "status_list", "title": "Go/no-go gates", "items": gates},
        ]
        approver = approver_for("hold_release", state["team"])
        if failing and not released:
            parts.append(
                {
                    "type": "callout",
                    "tone": "warn",
                    "text": f"Hold drafted for {approver.handle}, the release manager, to approve. "
                    "Nothing changes until they decide.",
                }
            )
        if state.get("incident"):
            parts.append(
                {
                    "type": "callout",
                    "tone": "warn",
                    "text": f"Linked incident {state['incident']}: this change reached production "
                    "shortly before the alert. Possible cause, not confirmed. See the incident "
                    "card in Production health.",
                }
            )
        if state.get("history"):
            parts.append({"type": "timeline", "events": state["history"]})
        parts.append({"type": "action_bar", "actions": ["open_detail", "ask_owner", "watch"]})

        card = Card(
            team=state["team"],
            agent=AGENT,
            thread_id=state["thread_id"],
            kind=kind,
            title=title[:120],
            why=why[:200],
            urgency=urgency,
            area=Area.changes,
            owner=change.get("approver"),
            expires_at=change["window_end"],
            parts=parts,
            sources=[Source(system="change", ref=change["id"])]
            + [Source(system="ci", ref=s["ref"]) for s in (build, tests) if s]
            + ([Source(system="alerts", ref=state["incident"])] if state.get("incident") else []),
        )
        audit.record(
            AGENT,
            "conclude",
            state["thread_id"],
            {
                "kind": kind.value,
                "urgency": urgency,
                "gates": {g["label"]: g["status"] for g in gates},
            },
        )
        review = None
        if failing and not released:
            review = ReviewRequest(
                action="hold_release",
                approver=approver.handle,
                approver_role=approver.role,
                draft={
                    "change_id": change["id"],
                    "message": f"Hold {change['id']}: {failing[0]['detail']}",
                },
                reason=card.why,
            )
            audit.record(
                AGENT,
                "propose",
                state["thread_id"],
                review.model_dump() | {"approver_source": approver.source},
            )
        return {"cards": [card], "review": review}

    def write(state: ReleaseState) -> ReleaseState:
        """Claude writes the card's words; urgency, gates and the review stay as decided."""
        facts = {"change": state.get("change"), "signals": state.get("signals") or {}}
        return {"cards": [reword(llm, AGENT, c, facts) for c in state.get("cards", [])]}

    def route(state: ReleaseState) -> str:
        return "review" if state.get("review") else END

    def review(state: ReleaseState) -> ReleaseState:
        raw = interrupt(state["review"].model_dump())
        decision = ReviewDecision.model_validate(raw)
        audit.record(
            AGENT,
            f"review.{decision.decision}",
            state["thread_id"],
            {"reviewer": decision.reviewer, "action": state["review"].action},
        )
        # Executing the approved action belongs to a separate executor with its own permissions.
        return {"decision": decision}

    g = StateGraph(ReleaseState)
    g.add_node("gather", gather)
    g.add_node("decide", decide)
    g.add_node("write", write)
    g.add_node("review", review)
    g.add_edge(START, "gather")
    g.add_edge("gather", "decide")
    g.add_edge("decide", "write")
    g.add_conditional_edges("write", route, ["review", END])
    g.add_edge("review", END)
    return g


def answer_recent_changes(
    tools: AgentTools, request: RecentChangesRequest, thread_id: str | None
) -> RecentChanges:
    """What shipped to production for a service lately, and which change windows are open.

    Release's answer to other agents. Read-only and deterministic: its own tools, no model.
    """
    now = datetime.now(UTC)
    since = now - timedelta(minutes=request.since_minutes)

    def about(service: str | None) -> bool:
        return not request.service or service == request.service

    events = tools.call(
        "hub.recent_events",
        thread_id,
        types=[EventType.deploy_finished],
        minutes=request.since_minutes,
    )
    deploys = [
        DeploySummary(
            service=e.data["service"],
            version=e.data["version"],
            status=e.data["status"],
            at=e.occurred_at,
            change_id=e.data.get("change_id"),
        )
        for e in events.items
        if e.data["environment"] == "production" and about(e.data["service"])
    ]
    deployed = {d.change_id for d in deploys}
    tickets = tools.call("change.upcoming", thread_id)
    changes = [
        ChangeSummary(**c.model_dump(include=set(ChangeSummary.model_fields)))
        for c in tickets.items
        # Deployed just now, or its window is open or closed within the period asked about.
        if c.id in deployed
        or (about(c.service) and c.window_start <= now and c.window_end >= since)
    ]
    kept = {c.id for c in changes} | {e.key for e in events.items}
    return RecentChanges(
        changes=changes,
        deploys=sorted(deploys, key=lambda d: d.at),
        sources=[s for s in [*tickets.sources, *events.sources] if s.ref in kept],
    )


def answer_pull_requests(
    tools: AgentTools, request: PullRequestsRequest, thread_id: str | None
) -> PullRequests:
    """Pull requests merged lately, all or those shipping under one change ticket.

    Release's answer to other agents. Read-only and deterministic: its own tools, no model.
    """
    merged = tools.call(
        "scm.list_pull_requests", thread_id, state="merged", hours=request.since_hours
    )
    kept = [p for p in merged.items if not request.change or p.change == request.change][:20]
    ids = {p.id for p in kept}
    return PullRequests(
        pull_requests=[
            PullRequestSummary(**p.model_dump(include=set(PullRequestSummary.model_fields)))
            for p in kept
        ],
        sources=[s for s in merged.sources if s.ref in ids],
    )
