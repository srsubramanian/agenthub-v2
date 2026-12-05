"""Incident orchestrator: composes one incident card from what the specialists know.

It wakes on ``IncidentSuspected`` (a rule in Ops watch: a serious alert with a production change
just before it) and on ``IncidentClosed``. It has **no tools**: it asks Ops watch which alerts are
firing and who is on call, and asks Release what changed. Then rules build the card: a timeline,
the possible causes ranked with their reasons, urgency and the owner. Claude only words it.

It may draft one action, ``suggest_rollback``, as a Review for the on-call person. It never rolls
anything back, never touches another agent's card and never emits events
(``docs/specialist-agents.md``, section 4).
"""

from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from teamhub_shared import audit
from teamhub_shared.approvers import approver_for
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

from teamhub_agents.context import AgentContext
from teamhub_agents.investigate import look_further, with_findings
from teamhub_agents.wording import reword

AGENT = AgentName.incident
WINDOW_MINUTES = 120
URGENCY = {"sev1": 100, "sev2": 90, "sev3": 65, "sev4": 40}  # a possible cause raises it a step
CLOSED_URGENCY = 20
KEEP_CLOSED = timedelta(hours=2)
ROLLBACK_WITHIN_MINUTES = 30  # only a very recent deploy is worth a rollback suggestion
SPECIALISTS = {"open_alerts": "Ops watch", "recent_changes": "Release"}


class IncidentState(TypedDict, total=False):
    team: str
    thread_id: str  # INC-<first alert ID>
    event: dict[str, Any] | None
    # Remembered across runs of the thread (checkpointer):
    incident: dict[str, Any]  # IncidentData of the alert that opened it
    closed_at: str | None
    # Per run:
    answers: dict[str, dict[str, Any] | None]  # question -> answer; None = not answered
    cards: list[Card]
    findings: list[dict[str, Any]]  # this run's investigate step; decide never reads it
    review: ReviewRequest | None
    decision: ReviewDecision | None


def _clock(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(UTC).strftime("%H:%M UTC")


def rank(fired_at: str, changes: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Possible causes, strongest first, each with the reasons a person can check.

    Fixed rules, no model: how close the deploy was to the alert, and how the deploy itself ended.
    Every entry is "possible"; nothing here assigns blame.
    """
    if not changes:
        return []
    fired = datetime.fromisoformat(fired_at)
    out = []
    for d in changes["deploys"]:
        minutes = (fired - datetime.fromisoformat(d["at"])).total_seconds() / 60
        if not 0 <= minutes <= WINDOW_MINUTES:
            continue
        minutes = round(minutes)
        score = 3 if minutes <= 15 else 2 if minutes <= 60 else 1
        reasons = [f"reached production {minutes} min before the alert"]
        if d["status"] != "succeeded":
            score += 1
            reasons.append(f"the deploy ended {d['status'].replace('_', ' ')}")
        out.append(
            d
            | {
                "name": d.get("change_id") or f"{d['service']} {d['version']}",
                "minutes_before": minutes,
                "score": score,
                "match": {3: "strong", 2: "fair"}.get(min(score, 3), "weak"),
                "reasons": reasons,
            }
        )
    return sorted(out, key=lambda d: (-d["score"], d["minutes_before"]))


def build_graph(ctx: AgentContext):
    llm = ctx.llm

    def gather(state: IncidentState) -> IncidentState:
        thread = state["thread_id"]
        incident = dict(state.get("incident") or {})
        closed_at = state.get("closed_at")
        raw = state.get("event")
        if raw:
            event = HubEvent.model_validate(raw)
            at = event.occurred_at.astimezone(UTC).isoformat()
            if event.type == EventType.incident_suspected:
                incident, closed_at = dict(event.data), None
            elif event.type == EventType.incident_closed:
                incident = incident or dict(event.data)
                closed_at = at

        answers: dict[str, dict[str, Any] | None] = {}
        if incident and not closed_at:
            service = incident.get("service")
            for question, args in (
                ("open_alerts", {"service": service}),
                ("recent_changes", {"service": service, "since_minutes": WINDOW_MINUTES}),
            ):
                answer = ctx.ask(question, thread, **args)
                answers[question] = answer.model_dump(mode="json") if answer else None
        audit.record(
            AGENT,
            "read",
            thread,
            {"asked": {q: "answered" if a else "none" for q, a in answers.items()}},
        )
        return {
            "incident": incident,
            "closed_at": closed_at,
            "answers": answers,
            "event": None,
            "decision": None,
        }

    def decide(state: IncidentState) -> IncidentState:
        incident, thread = state.get("incident") or {}, state["thread_id"]
        if not incident:
            audit.record(AGENT, "conclude", thread, {"card": None, "why": "no incident known"})
            return {"cards": [], "review": None}
        alert_id, severity = incident["alert_id"], incident["severity"]
        service = incident.get("service") or "an unnamed service"
        fired_at = incident.get("fired_at") or datetime.now(UTC).isoformat()
        answers = state.get("answers") or {}
        alerts, changes = answers.get("open_alerts"), answers.get("recent_changes")
        causes = rank(fired_at, changes)
        on_call = (alerts or {}).get("on_call")
        sources = {("alerts", alert_id): Source(system="alerts", ref=alert_id)}
        for answer in (alerts, changes):
            for s in (answer or {}).get("sources", []):
                sources[(s["system"], s["ref"])] = Source(**s)
        parts: list[dict[str, Any]] = []
        review = None

        if state.get("closed_at"):
            closed = state["closed_at"]
            urgency = CLOSED_URGENCY
            title = f"Incident on {service}: resolved"
            why = f"{alert_id} resolved at {_clock(closed)}; it fired at {_clock(fired_at)}"
            parts.append({"type": "callout", "tone": "good", "text": why + "."})
        else:
            urgency = URGENCY.get(severity, URGENCY["sev3"])
            title = f"Incident on {service}: {incident['title']}"
            why = f"{severity.upper()} on {service} since {_clock(fired_at)}"
            firing = (alerts or {}).get("alerts") or []
            items = [
                {
                    "label": f"{a['severity'].upper()} {a['id']}",
                    "status": "fail" if a["severity"] in ("sev1", "sev2") else "warn",
                    "detail": a["title"],
                }
                for a in firing[:5]
            ] or [
                {
                    "label": f"{severity.upper()} {alert_id}",
                    "status": "fail",
                    "detail": incident["title"],
                }
            ]
            parts.append(
                {"type": "status_list", "title": "Alerts (from Ops watch)", "items": items}
            )
            if causes:
                top = causes[0]
                why += (
                    f"; possible cause {top['name']}, deployed {top['minutes_before']} min before"
                )
                parts.append(
                    {
                        "type": "status_list",
                        "title": "Possible causes, strongest first (from Release)",
                        "items": [
                            {
                                "label": c["name"],
                                "status": "warn",
                                "detail": f"Possible ({c['match']} match): {c['service']} "
                                f"{c['version']} " + " and ".join(c["reasons"]) + ".",
                            }
                            for c in causes[:3]
                        ],
                    }
                )
            elif changes is not None:
                parts.append(
                    {
                        "type": "text",
                        "text": f"Release now reports no production change to {service} in the "
                        f"last {WINDOW_MINUTES} minutes.",
                    }
                )
            for question, name in SPECIALISTS.items():
                if answers.get(question) is None:
                    parts.append(
                        {
                            "type": "callout",
                            "tone": "warn",
                            "text": f"{name} did not answer, so its part of this picture is "
                            "unknown, not clear.",
                        }
                    )
            events = [
                {"at": fired_at, "label": f"{alert_id} fired: {incident['title']}", "tone": "bad"}
            ]
            events += [
                {
                    "at": c["at"],
                    "label": f"{c['name']}: {c['service']} {c['version']} deployed to production",
                    "tone": "info",
                }
                for c in causes[:4]
            ]
            parts.append({"type": "timeline", "events": sorted(events, key=lambda e: e["at"])})

            top = causes[0] if causes else None
            if top and top["minutes_before"] <= ROLLBACK_WITHIN_MINUTES:
                approver = approver_for(
                    "suggest_rollback", state["team"], shifts=[on_call] if on_call else []
                )
                review = ReviewRequest(
                    action="suggest_rollback",
                    approver=approver.handle,
                    approver_role=approver.role,
                    draft={
                        "alert_id": alert_id,
                        "change_id": top.get("change_id"),
                        "service": top["service"],
                        "version": top["version"],
                        "message": f"Consider rolling back {top['service']} {top['version']}: it "
                        f"reached production {top['minutes_before']} min before {alert_id}.",
                    },
                    reason=f"{top['name']} is a possible cause of {alert_id} on {service}",
                )
                parts.append(
                    {
                        "type": "callout",
                        "tone": "warn",
                        "text": f"Rollback suggestion drafted for {approver.handle}, the on-call "
                        "lead, to approve. Nothing is rolled back by the hub.",
                    }
                )
        if on_call:
            person = {"type": "person", "name": on_call["name"], "role": "On call"}
            parts.append(person | ({"handle": on_call["handle"]} if on_call.get("handle") else {}))
        parts.append(
            {
                "type": "text",
                "text": "Composed by the incident orchestrator from Ops watch and Release.",
            }
        )
        parts.append({"type": "action_bar", "actions": ["open_detail", "ask_owner", "watch"]})

        closed = state.get("closed_at")
        card = Card(
            team=state["team"],
            agent=AGENT,
            thread_id=thread,
            kind=CardKind.incident,
            title=title[:120],
            why=why[:200],
            urgency=urgency,
            area=Area.production_health,
            owner=(on_call or {}).get("handle"),
            expires_at=datetime.fromisoformat(closed) + KEEP_CLOSED if closed else None,
            parts=parts,
            sources=list(sources.values()),
        )
        audit.record(
            AGENT,
            "conclude",
            thread,
            {
                "kind": card.kind.value,
                "urgency": urgency,
                "closed": bool(closed),
                "possible_causes": [f"{c['name']} ({c['match']})" for c in causes],
                "unanswered": [q for q, a in answers.items() if a is None],
            },
        )
        if review:
            audit.record(
                AGENT, "propose", thread, review.model_dump() | {"approver_source": approver.source}
            )
        return {"cards": [card], "review": review}

    def investigate(state: IncidentState) -> IncidentState:
        """Claude may look further, inside a budget. Its findings are a labelled hint: they are
        written after the rules decided and never change urgency, sources, reviews or events."""
        cards = state.get("cards", [])
        facts = {"incident": state.get("incident"), "answers": state.get("answers")}
        found = look_further(ctx.investigator, cards[0], facts) if cards else []
        return {"findings": found}  # always set, so an old run's findings never linger

    def write(state: IncidentState) -> IncidentState:
        """Claude words how the pieces fit; urgency, causes and the review stay as decided."""
        facts = {"incident": state.get("incident"), "answers": state.get("answers")}
        cards = [reword(llm, AGENT, c, facts) for c in state.get("cards", [])]
        return {"cards": [with_findings(c, state.get("findings")) for c in cards]}

    def route(state: IncidentState) -> str:
        return "review" if state.get("review") else END

    def review(state: IncidentState) -> IncidentState:
        raw = interrupt(state["review"].model_dump())
        decision = ReviewDecision.model_validate(raw)
        audit.record(
            AGENT,
            f"review.{decision.decision}",
            state["thread_id"],
            {"reviewer": decision.reviewer, "action": state["review"].action},
        )
        # Executing an approved action belongs to a separate executor with its own permissions.
        return {"decision": decision}

    g = StateGraph(IncidentState)
    g.add_node("gather", gather)
    g.add_node("decide", decide)
    g.add_node("investigate", investigate)
    g.add_node("write", write)
    g.add_node("review", review)
    g.add_edge(START, "gather")
    g.add_edge("gather", "decide")
    g.add_edge("decide", "investigate")
    g.add_edge("investigate", "write")
    g.add_conditional_edges("write", route, ["review", END])
    g.add_edge("review", END)
    return g
