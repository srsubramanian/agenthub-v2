"""The questions agents may ask each other: a fixed catalog of typed requests and answers.

There is no free text between agents. A question is a name and typed arguments; an answer is typed
data with sources. So an instruction hidden in one agent's inputs cannot travel to another agent,
and asking grants nothing but the answer. Design: ``docs/specialist-agents.md``, section 3.
"""

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from teamhub_shared.models import AgentName, Source


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecentChangesRequest(_Request):
    service: str | None = Field(default=None, max_length=80)
    since_minutes: int = Field(default=120, ge=1, le=1440)


class ChangeSummary(BaseModel):
    id: str
    title: str
    status: str
    service: str | None = None
    window_start: datetime
    window_end: datetime


class DeploySummary(BaseModel):
    service: str
    version: str
    status: str  # succeeded | failed | rolled_back
    at: datetime
    change_id: str | None = None


class RecentChanges(BaseModel):
    """What shipped, or is shipping, to production for a service lately."""

    changes: list[ChangeSummary] = Field(default_factory=list, max_length=20)
    deploys: list[DeploySummary] = Field(default_factory=list, max_length=20)
    sources: list[Source] = Field(default_factory=list, max_length=40)


class OpenAlertsRequest(_Request):
    service: str | None = Field(default=None, max_length=80)
    since_minutes: int = Field(default=240, ge=1, le=1440)


class AlertSummary(BaseModel):
    id: str
    severity: str
    title: str
    service: str | None = None
    since: datetime | None = None


class OnCallSummary(BaseModel):
    name: str
    handle: str | None = None
    role: str | None = Field(default=None, max_length=40)  # the schedule's role, e.g. primary


class OpenAlerts(BaseModel):
    """Alerts that are firing now for a service (or the team), and who is on call."""

    alerts: list[AlertSummary] = Field(default_factory=list, max_length=20)
    on_call: OnCallSummary | None = None
    sources: list[Source] = Field(default_factory=list, max_length=40)


class PullRequestsRequest(_Request):
    change: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9._#-]+$")
    since_hours: int = Field(default=24, ge=1, le=168)


class PullRequestSummary(BaseModel):
    id: str
    title: str
    author: str
    merged_at: datetime | None = None
    change: str | None = None


class PullRequests(BaseModel):
    """Pull requests merged lately, all of them or those that ship under one change ticket."""

    pull_requests: list[PullRequestSummary] = Field(default_factory=list, max_length=20)
    sources: list[Source] = Field(default_factory=list, max_length=40)


@dataclass(frozen=True)
class Question:
    name: str
    answered_by: AgentName  # exactly one agent answers each question
    request: type[BaseModel]
    answer: type[BaseModel]


QUESTIONS: dict[str, Question] = {
    q.name: q
    for q in (
        Question("recent_changes", AgentName.release, RecentChangesRequest, RecentChanges),
        Question("open_alerts", AgentName.ops_watch, OpenAlertsRequest, OpenAlerts),
        Question("pull_requests", AgentName.release, PullRequestsRequest, PullRequests),
    )
}
