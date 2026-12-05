"""Read-only connector protocols. No method here may change external state."""

from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field


class ChangeTicket(BaseModel):
    id: str
    team: str
    title: str
    status: str
    window_start: datetime
    window_end: datetime
    approver: str | None = None
    branch: str = "main"  # the branch this change ships from
    service: str | None = None  # the service this change ships, when the ticket says


class PipelineRun(BaseModel):
    id: str
    team: str
    status: str  # passed | failed | running
    finished_at: datetime | None = None
    branch: str | None = None


class PullRequest(BaseModel):
    """A pull request as the hub sees it, whichever source-control system it came from."""

    id: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9._#-]+$")
    title: str
    author: str
    state: str  # open | merged | declined
    branch: str  # the branch it comes from
    target: str = "main"
    updated_at: datetime
    merged_at: datetime | None = None
    change: str | None = None  # the change ticket it ships under, when the system links one
    url: str | None = None


class ChangeSource(Protocol):
    def upcoming_changes(self, team: str, hours: int = 24) -> list[ChangeTicket]: ...


class PipelineSource(Protocol):
    def recent_runs(self, team: str, hours: int = 24) -> list[PipelineRun]: ...


class Alert(BaseModel):
    id: str
    team: str
    severity: str = "sev3"  # sev1 (worst) to sev4
    title: str = ""
    service: str | None = None
    since: datetime | None = None


class AlertSource(Protocol):
    def open_alerts(self, team: str) -> list[dict[str, Any]]: ...


class OnCallShift(BaseModel):
    team: str
    role: str
    person: str
    handle: str | None = None
    until: datetime | None = None


class OnCallSource(Protocol):
    def on_call(self, team: str) -> list[OnCallShift]: ...
