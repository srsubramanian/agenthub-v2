"""Ops watch agent: one alert becomes one card: how bad it is, who is on call and what changed.

It wakes on ``AlertFired`` and ``AlertResolved``. Each alert is one LangGraph thread, so the card
updates in place and closes when the alert resolves. It reads alerts and the on-call rota with its
own tools, and **asks Release** what shipped to the service just before; it has no CI or change
tools of its own. A change is only ever shown as *possible*, with its reasons, never as blame.

Read-only: it drafts nothing yet. Paging and rollback suggestions will be Reviews for a named
person (``docs/specialist-agents.md``).
"""

from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from teamhub_shared import audit
from teamhub_shared.consults import AlertSummary, OnCallSummary, OpenAlerts, OpenAlertsRequest
from teamhub_shared.models import AgentName, Area, Card, CardKind, EventType, HubEvent, Source
from teamhub_shared.tools import AgentTools, ToolFailed

from teamhub_agents.context import AgentContext
from teamhub_agents.investigate import look_further, with_findings
from teamhub_agents.wording import reword

AGENT = AgentName.ops_watch
HISTORY = 6  # events shown on the card's timeline
WINDOW_MINUTES = 120  # how far back a production change counts as "just before" the alert
URGENCY = {"sev1": 95, "sev2": 85, "sev3": 60, "sev4": 35}
RESOLVED_URGENCY = 20
INCIDENT_SEVERITIES = ("sev1", "sev2")  # with a recent production change: hand over
FOLDED_URGENCY = 40  # below break-in: the incident card carries the urgency
KEEP_RESOLVED = timedelta(hours=2)


class OpsState(TypedDict, total=False):
    team: str
    thread_id: str  # the alert ID
    event: dict[str, Any] | None  # the HubEvent that woke this run, if any
    # Remembered across runs of the thread (checkpointer):
    alert: dict[str, Any]  # severity, title, service, fired_at, resolved_at
    history: list[dict[str, str]]
    suspected: dict[str, Any] | None  # the IncidentSuspected data last emitted, while it is open
    folded: bool  # the incident card is up: this card is only a link to it
    # Per run:
    on_call: dict[str, Any] | None
    related: dict[str, Any] | None  # Release's answer; None = asked and not answered
    asked: bool
    cards: list[Card]
    findings: list[dict[str, Any]]  # this run's investigate step; decide never reads it
    emit: list[dict[str, Any]]  # hub events for the dispatcher to publish (spec.emits)


def _clock(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(UTC).strftime("%H:%M UTC")


def incident_thread(alert_id: str) -> str:
    """The incident's thread: derived from its first alert until an incident system gives an ID."""
    return f"INC-{alert_id}"


def suspects(alert: dict[str, Any], related: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Production deploys that finished shortly before the alert fired, nearest first."""
    if not related:
        return []
    fired = datetime.fromisoformat(alert["fired_at"])
    out = []
    for d in related["deploys"]:
        minutes = (fired - datetime.fromisoformat(d["at"])).total_seconds() / 60
        if 0 <= minutes <= WINDOW_MINUTES:
            name = d.get("change_id") or f"{d['service']} {d['version']}"
            out.append(d | {"name": name, "minutes_before": round(minutes)})
    return sorted(out, key=lambda d: d["minutes_before"])


def build_graph(ctx: AgentContext):
    llm = ctx.llm

    def gather(state: OpsState) -> OpsState:
        thread = state["thread_id"]
        alert: dict[str, Any] = dict(state.get("alert") or {})
        history = list(state.get("history") or [])

        raw = state.get("event")
        if raw:
            event = HubEvent.model_validate(raw)
            at = event.occurred_at.astimezone(UTC).isoformat()
            d = event.data
            if event.type == EventType.incident_opened:
                label, tone = "Incident card opened; this alert is part of it", "info"
            elif event.type == EventType.alert_fired:
                label, tone = f"{d['severity']} fired: {d['title']}", "bad"
                if at >= alert.get("fired_at", ""):
                    alert |= {k: d.get(k) for k in ("severity", "title", "service")}
                    alert["fired_at"] = at
                    if at > alert.get("resolved_at", ""):
                        alert.pop("resolved_at", None)  # it fired again after resolving
                else:
                    label += " (older than what we know; ignored)"
            else:
                label, tone = "Alert resolved", "good"
                if at >= alert.get("fired_at", "") and at >= alert.get("resolved_at", ""):
                    alert["resolved_at"] = at
                    alert.setdefault("fired_at", at)
                    for k in ("severity", "title", "service"):
                        alert.setdefault(k, d.get(k))
                else:
                    label += " (older than what we know; ignored)"
            history = [*history, {"at": at, "label": label, "tone": tone}][-HISTORY:]

        if not alert:
            # No event yet (a run by hand): take the alert from the alerting system, if it is open.
            for a in ctx.tools.call("alerts.open", thread).items:
                if a.id == thread:
                    since = (a.since or datetime.now(UTC)).astimezone(UTC).isoformat()
                    alert = a.model_dump(include={"severity", "title", "service"})
                    alert["fired_at"] = since

        on_call = None
        try:
            shifts = ctx.tools.call("oncall.current", thread).items
            first = next((s for s in shifts if s.role.lower() == "primary"), None) or next(
                iter(shifts), None
            )
            on_call = first.model_dump(mode="json") if first else None
        except ToolFailed:
            pass  # the card says nobody is known to be on call; the alert still shows

        related, asked = None, False
        if alert and not alert.get("resolved_at") and alert.get("service"):
            asked = True
            answer = ctx.ask(
                "recent_changes", thread, service=alert["service"], since_minutes=WINDOW_MINUTES
            )
            related = answer.model_dump(mode="json") if answer else None

        audit.record(
            AGENT,
            "read",
            thread,
            {
                "alert": bool(alert),
                "on_call": bool(on_call),
                "recent_changes": "not asked" if not asked else "answered" if related else "none",
            },
        )
        opened = bool(raw) and raw["type"] == EventType.incident_opened.value
        return {
            "alert": alert,
            "history": history,
            "folded": bool(alert)
            and not alert.get("resolved_at")
            and (opened or state.get("folded", False)),
            "on_call": on_call,
            "related": related,
            "asked": asked,
        }

    def decide(state: OpsState) -> OpsState:
        alert, thread = state.get("alert") or {}, state["thread_id"]
        if not alert:
            audit.record(AGENT, "conclude", thread, {"card": None, "why": "no such alert"})
            return {"cards": [], "emit": []}
        severity = alert.get("severity") or "sev3"
        service = alert.get("service") or "an unnamed service"
        title = alert.get("title") or thread
        resolved = alert.get("resolved_at")
        related, asked = state.get("related"), state.get("asked")
        likely = [] if resolved else suspects(alert, related)
        on_call = state.get("on_call")
        sources = [Source(system="alerts", ref=thread)]
        parts: list[dict[str, Any]] = []

        if resolved:
            urgency = RESOLVED_URGENCY
            minutes = round(
                (
                    datetime.fromisoformat(resolved) - datetime.fromisoformat(alert["fired_at"])
                ).total_seconds()
                / 60
            )
            card_title = f"{title}: resolved"
            why = f"Resolved at {_clock(resolved)}, {minutes} min after it fired on {service}"
            parts.append({"type": "callout", "tone": "good", "text": why + "."})
        else:
            urgency = URGENCY.get(severity, URGENCY["sev3"])
            card_title = f"{severity.upper()} on {service}: {title}"
            why = f"{severity.upper()} alert on {service} since {_clock(alert['fired_at'])}"
            if likely:
                first = likely[0]
                why += f"; {first['name']} deployed {first['minutes_before']} min before"
            parts.append(
                {
                    "type": "status_list",
                    "title": "Alert",
                    "items": [
                        {
                            "label": severity.upper(),
                            "status": "fail" if severity in ("sev1", "sev2") else "warn",
                            "detail": title,
                        }
                    ],
                }
            )
            if likely:
                parts.append(
                    {
                        "type": "status_list",
                        "title": "Possible related changes (from Release)",
                        "items": [
                            {
                                "label": d["name"],
                                "status": "warn",
                                "detail": f"Possible: {d['service']} {d['version']} reached "
                                f"production {d['minutes_before']} min before the alert "
                                f"({d['status'].replace('_', ' ')}).",
                            }
                            for d in likely[:3]
                        ],
                    }
                )
                sources += [Source(**s) for s in related["sources"]]
            elif asked and related is None:
                parts.append(
                    {
                        "type": "callout",
                        "tone": "warn",
                        "text": "Release did not answer, so recent changes are unknown. "
                        "Do not read this as no change.",
                    }
                )
            elif asked:
                parts.append(
                    {
                        "type": "text",
                        "text": f"Release reports no production change to {service} in the "
                        f"last {WINDOW_MINUTES} minutes.",
                    }
                )
        # Rule for handing over to the incident orchestrator: a serious alert AND a production
        # change just before it. Emitted on every run while it holds, so the incident card
        # follows the alert; the event key is the same for the same cause, so nothing loops.
        emit: list[dict[str, Any]] = []
        suspected = state.get("suspected")
        if not resolved and severity in INCIDENT_SEVERITIES and likely:
            suspected = {
                "alert_id": thread,
                "severity": severity,
                "title": title,
                "service": alert.get("service"),
                "fired_at": alert["fired_at"],
                "change_id": likely[0].get("change_id"),
                "reasons": [
                    f"{d['name']} reached production {d['minutes_before']} min before the alert"
                    for d in likely[:3]
                ],
            }
            emit.append({"type": EventType.incident_suspected.value, "data": suspected})
        elif resolved and suspected:
            emit.append({"type": EventType.incident_closed.value, "data": suspected})
            suspected = None

        if state.get("folded") and not resolved:
            # The incident card tells this story now. This card stays as a quiet link to it.
            urgency = min(urgency, FOLDED_URGENCY)
            card_title = f"{title}: part of incident {incident_thread(thread)}"
            why = f"Folded into the incident card for {thread}"
            parts = [
                {
                    "type": "text",
                    "text": "See the incident card in this area. It combines this alert with "
                    "what Release knows about recent changes.",
                }
            ]
        if on_call:
            person = {"type": "person", "name": on_call["person"], "role": "On call"}
            parts.append(person | ({"handle": on_call["handle"]} if on_call.get("handle") else {}))
        elif not resolved:
            parts.append({"type": "callout", "tone": "warn", "text": "Nobody is known on call."})
        if state.get("history"):
            parts.append({"type": "timeline", "events": state["history"]})
        parts.append({"type": "action_bar", "actions": ["open_detail", "ask_owner", "watch"]})

        card = Card(
            team=state["team"],
            agent=AGENT,
            thread_id=thread,
            kind=CardKind.incident,
            title=card_title[:120],
            why=why[:200],
            urgency=urgency,
            area=Area.production_health,
            owner=(on_call or {}).get("handle"),
            expires_at=datetime.fromisoformat(resolved) + KEEP_RESOLVED if resolved else None,
            parts=parts,
            sources=list({(s.system, s.ref): s for s in sources}.values()),
        )
        audit.record(
            AGENT,
            "conclude",
            thread,
            {
                "kind": card.kind.value,
                "urgency": urgency,
                "resolved": bool(resolved),
                "possible_changes": [d["name"] for d in likely],
                "folded": bool(state.get("folded")) and not resolved,
                "emits": [e["type"] for e in emit],
                "recent_changes": "not asked" if not asked else "answered" if related else "none",
            },
        )
        return {"cards": [card], "emit": emit, "suspected": suspected}

    def investigate(state: OpsState) -> OpsState:
        """Claude may look further, inside a budget. Its findings are a labelled hint: they are
        written after the rules decided and never change urgency, sources, reviews or events."""
        cards = state.get("cards", [])
        facts = {"alert": state.get("alert"), "recent_changes": state.get("related")}
        found = look_further(ctx.investigator, cards[0], facts) if cards else []
        return {"findings": found}  # always set, so an old run's findings never linger

    def write(state: OpsState) -> OpsState:
        """Claude writes the card's words; urgency and the possible changes stay as decided."""
        facts = {"alert": state.get("alert"), "recent_changes": state.get("related")}
        cards = [reword(llm, AGENT, c, facts) for c in state.get("cards", [])]
        return {"cards": [with_findings(c, state.get("findings")) for c in cards]}

    g = StateGraph(OpsState)
    g.add_node("gather", gather)
    g.add_node("decide", decide)
    g.add_node("investigate", investigate)
    g.add_node("write", write)
    g.add_edge(START, "gather")
    g.add_edge("gather", "decide")
    g.add_edge("decide", "investigate")
    g.add_edge("investigate", "write")
    g.add_edge("write", END)
    return g


def answer_open_alerts(
    tools: AgentTools, request: OpenAlertsRequest, thread_id: str | None
) -> OpenAlerts:
    """Which alerts are firing now for a service, and who is on call.

    Ops watch's answer to other agents. Read-only and deterministic: its own tools, no model.
    """

    def about(service: str | None) -> bool:
        return not request.service or service == request.service

    listed = tools.call("alerts.open", thread_id)
    alerts = {
        a.id: AlertSummary(**a.model_dump(include=set(AlertSummary.model_fields)))
        for a in listed.items
        if about(a.service)
    }
    sources = [s for s in listed.sources if s.ref in alerts]
    # Alerts the hub heard about as events: firing if no later resolve.
    events = tools.call(
        "hub.recent_events",
        thread_id,
        types=[EventType.alert_fired, EventType.alert_resolved],
        minutes=request.since_minutes,
    )
    latest: dict[str, HubEvent] = {}
    for e in sorted(events.items, key=lambda e: e.occurred_at):
        latest[e.data["alert_id"]] = e
    for alert_id, e in latest.items():
        if e.type == EventType.alert_fired and about(e.data.get("service")):
            alerts[alert_id] = AlertSummary(
                id=alert_id,
                severity=e.data["severity"],
                title=e.data["title"],
                service=e.data.get("service"),
                since=e.occurred_at,
            )
            sources.append(Source(system="alerts", ref=alert_id))
        elif e.type == EventType.alert_resolved:
            alerts.pop(alert_id, None)
    on_call = None
    try:
        shifts = tools.call("oncall.current", thread_id).items
        first = next((s for s in shifts if s.role.lower() == "primary"), None) or next(
            iter(shifts), None
        )
        on_call = (
            OnCallSummary(name=first.person, handle=first.handle, role=first.role)
            if first
            else None
        )
    except ToolFailed:
        pass
    return OpenAlerts(
        alerts=sorted(alerts.values(), key=lambda a: a.severity),
        on_call=on_call,
        sources=list({s.ref: s for s in sources if s.ref in alerts}.values()),
    )
