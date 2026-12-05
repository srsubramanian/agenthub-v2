"""What wakes each agent, and which thread it works on.

Events: ``routing.ROUTES`` (one EventBridge rule per route, from ``routing.event_patterns()``).
Schedules: from the agent specs, mirrored into EventBridge Scheduler by infra. Schedules stay as
a safety net for anything an event missed. Thread IDs are meaningful: change ticket for release
events, incident ID for alerts, team+date for briefings.
"""

from dataclasses import dataclass
from datetime import date

from teamhub_shared.models import AgentName

from teamhub_agents.routing import ROUTES
from teamhub_agents.specs import SPECS


@dataclass(frozen=True)
class Trigger:
    agent: AgentName | None  # None: the event names the agent (review decisions)
    kind: str  # "event" | "schedule"
    spec: str  # EventBridge detail-type, or cron expression (UTC)


SCHEDULES: list[Trigger] = [
    Trigger(s.name, "schedule", cron) for s in SPECS for cron in s.schedules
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
