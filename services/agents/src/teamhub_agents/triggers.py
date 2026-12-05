"""What wakes each agent, and which thread it works on.

Events: ``routing.ROUTES`` (one EventBridge rule per route, from ``routing.event_patterns()``).
Schedules: below, mirrored into EventBridge Scheduler by infra. Schedules stay as a safety net for
anything an event missed. Thread IDs are meaningful: change ticket for release events, incident ID
for alerts, team+date for briefings.
"""

from dataclasses import dataclass
from datetime import date

from teamhub_shared.models import AgentName

from teamhub_agents.routing import ROUTES


@dataclass(frozen=True)
class Trigger:
    agent: AgentName | None  # None: the event names the agent (review decisions)
    kind: str  # "event" | "schedule"
    spec: str  # EventBridge detail-type, or cron expression (UTC)


SCHEDULES: list[Trigger] = [
    Trigger(
        AgentName.briefing, "schedule", "cron(0 8 ? * MON-FRI *)"
    ),  # local 08:00, set TZ in infra
    Trigger(AgentName.briefing, "schedule", "cron(0 17 ? * MON-FRI *)"),
    Trigger(AgentName.release, "schedule", "rate(1 hour)"),  # release days only; filtered in worker
]

TRIGGERS: list[Trigger] = SCHEDULES + [
    Trigger(r.agent, "event", t.value) for r in ROUTES for t in sorted(r.types)
]


def thread_id_for(
    agent: AgentName, *, team: str, ref: str | None = None, day: date | None = None
) -> str:
    if agent == AgentName.briefing:
        return f"briefing:{team}:{(day or date.today()).isoformat()}"
    if not ref:
        raise ValueError(f"{agent} needs a change ticket, release or incident ID as thread ref")
    return ref
