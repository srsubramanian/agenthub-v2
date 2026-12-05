"""Models that cross a process or network boundary. Source of truth for the API contract."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class AgentName(StrEnum):
    release = "release"
    quality = "quality"
    ops_watch = "ops_watch"
    knowledge = "knowledge"
    briefing = "briefing"


class CardKind(StrEnum):
    briefing = "briefing"
    release_slipping = "release_slipping"
    go_no_go = "go_no_go"
    live_window = "live_window"
    incident = "incident"
    info = "info"


class Source(BaseModel):
    """Where a fact came from. Every card and answer cites its sources."""

    system: str = Field(description="System of record, e.g. jira, ci, change, alerts, brain")
    ref: str = Field(description="ID or URL in that system")
    taught_by: str | None = Field(default=None, description="Person who taught a brain fact")


class Card(BaseModel):
    id: str = Field(default_factory=lambda: _id("card"))
    team: str
    agent: AgentName
    thread_id: str = Field(description="Release ID, incident ID or change ticket")
    kind: CardKind
    title: str
    why: str = Field(min_length=1, description="One line: why this card is on the canvas now")
    urgency: int = Field(ge=0, le=100)
    body: dict[str, Any] = Field(default_factory=dict)
    sources: list[Source] = Field(default_factory=list)
    pinned: bool = False
    created_at: datetime = Field(default_factory=_now)


class InboxKind(StrEnum):
    notify = "notify"
    question = "question"
    review = "review"


class InboxItem(BaseModel):
    id: str = Field(default_factory=lambda: _id("inbox"))
    person: str
    agent: AgentName
    thread_id: str
    kind: InboxKind
    title: str
    payload: dict[str, Any] = Field(default_factory=dict)
    approver: str | None = None
    status: str = "open"
    created_at: datetime = Field(default_factory=_now)


class ReviewRequest(BaseModel):
    """Payload an agent passes to LangGraph interrupt() when it wants to change state."""

    action: str = Field(description="e.g. post_status_update, hold_release, rollback")
    approver: str = Field(description="Named person who must approve")
    draft: dict[str, Any]
    reason: str
    allowed: list[str] = Field(default_factory=lambda: ["approve", "edit", "reject"])


class ReviewDecision(BaseModel):
    """What the approver sends back; resumes the paused run."""

    decision: str = Field(pattern="^(approve|edit|reject)$")
    reviewer: str
    edited_draft: dict[str, Any] | None = None
    comment: str | None = None


class LiveEvent(BaseModel):
    """Envelope for WebSocket messages to the canvas."""

    type: str = Field(description="card.upserted, card.removed, inbox.created, ...")
    payload: dict[str, Any]
    at: datetime = Field(default_factory=_now)
