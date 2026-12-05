"""In-memory fakes for tests and local runs. Same read-only surface as the real connectors."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from teamhub_shared.connectors.base import ChangeTicket, OnCallShift, PipelineRun


@dataclass
class FakeSystems:
    changes: list[ChangeTicket] = field(default_factory=list)
    runs: list[PipelineRun] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    shifts: list[OnCallShift] = field(default_factory=list)

    def upcoming_changes(self, team: str, hours: int = 24) -> list[ChangeTicket]:
        horizon = datetime.now(UTC) + timedelta(hours=hours)
        return [c for c in self.changes if c.team == team and c.window_start <= horizon]

    def recent_runs(self, team: str, hours: int = 24) -> list[PipelineRun]:
        return [r for r in self.runs if r.team == team]

    def open_alerts(self, team: str) -> list[dict[str, Any]]:
        return [a for a in self.alerts if a.get("team") == team]

    def on_call(self, team: str) -> list[OnCallShift]:
        return [s for s in self.shifts if s.team == team]


def demo_systems(team: str = "payments-core") -> FakeSystems:
    now = datetime.now(UTC)
    return FakeSystems(
        changes=[
            ChangeTicket(
                id="CHG-1042",
                team=team,
                title="Settlement service 4.2",
                status="approved",
                window_start=now + timedelta(hours=6),
                window_end=now + timedelta(hours=8),
                service="settlement-service",
                approver="priya.n",  # fake; approved the change. Holds go to the release manager
            )
        ],
        runs=[
            PipelineRun(
                id="run-881",
                team=team,
                status="failed",
                finished_at=now - timedelta(hours=2),
                branch="main",
            )
        ],
        shifts=[
            OnCallShift(
                team=team,
                role="Primary",
                person="Priya N.",
                handle="priya.n",
                until=now + timedelta(hours=14),
            ),
            OnCallShift(
                team=team,
                role="Secondary",
                person="Marco D.",
                handle="marco.d",
                until=now + timedelta(hours=14),
            ),
        ],
    )
