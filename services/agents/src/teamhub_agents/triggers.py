"""What wakes each agent, and which thread an event belongs to.

These definitions are mirrored into EventBridge rules and schedules by infra. Thread IDs are
meaningful: change ticket for release events, incident ID for alerts, team+date for briefings.
"""

from dataclasses import dataclass
from datetime import date

from teamhub_shared.models import AgentName


@dataclass(frozen=True)
class Trigger:
    agent: AgentName
    kind: str  # "event" | "schedule"
    spec: str  # EventBridge detail-type, or cron expression (UTC)


TRIGGERS: list[Trigger] = [
    Trigger(
        AgentName.briefing, "schedule", "cron(0 8 ? * MON-FRI *)"
    ),  # local 08:00, set TZ in infra
    Trigger(AgentName.briefing, "schedule", "cron(0 17 ? * MON-FRI *)"),
    Trigger(AgentName.release, "event", "ChangeTicketUpdated"),
    Trigger(AgentName.release, "event", "PipelineRunFinished"),
    Trigger(AgentName.release, "schedule", "rate(1 hour)"),  # release days only; filtered in worker
]


def thread_id_for(
    agent: AgentName, *, team: str, ref: str | None = None, day: date | None = None
) -> str:
    if agent == AgentName.briefing:
        return f"briefing:{team}:{(day or date.today()).isoformat()}"
    if not ref:
        raise ValueError(f"{agent} needs a change ticket, release or incident ID as thread ref")
    return ref
