"""Models that cross a process or network boundary. Source of truth for the API contract."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from teamhub_shared.edits import MAX_REQUEST, EditOp, ReviewAction, Selection
from teamhub_shared.parts import CardAction, Part, compose_parts, looks_like_pan

__all__ = ["EditOp", "ReviewAction", "Selection"]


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
    assistant = "assistant"  # the canvas assistant answering a person's request


class CardKind(StrEnum):
    briefing = "briefing"
    release_slipping = "release_slipping"
    go_no_go = "go_no_go"
    live_window = "live_window"
    incident = "incident"
    info = "info"


class Area(StrEnum):
    """The ten areas a team watches daily. The canvas groups tiles by area."""

    production_health = "production_health"
    payment_flow = "payment_flow"
    changes = "changes"
    pipelines = "pipelines"
    testing = "testing"
    work_in_flight = "work_in_flight"
    environments = "environments"
    data_jobs = "data_jobs"
    security = "security"
    people = "people"


AREA_LABELS: dict[Area, str] = {
    Area.production_health: "Production health",
    Area.payment_flow: "Payment flow",
    Area.changes: "Changes and releases",
    Area.pipelines: "Pipelines",
    Area.testing: "Testing",
    Area.work_in_flight: "Work in flight",
    Area.environments: "Environments",
    Area.data_jobs: "Data jobs",
    Area.security: "Security and compliance",
    Area.people: "People and support",
}


class Source(BaseModel):
    """Where a fact came from. Every card and answer cites its sources."""

    system: str = Field(description="System of record, e.g. jira, ci, change, alerts, brain")
    ref: str = Field(description="ID or URL in that system")
    taught_by: str | None = Field(default=None, description="Person who taught a brain fact")


class Card(BaseModel):
    """The fixed card frame plus a body composed from the parts catalog.

    The frame (urgency, why, sources, owner, expiry, thread, team, area) is the same for every card
    so the canvas can sort, group and explain any card. The body is ``parts``: declarative JSON from
    :mod:`teamhub_shared.parts`. Invalid parts are replaced by plain text and listed in
    ``part_issues``; they never reject the card. ``body`` is the legacy free-form field.
    """

    id: str = Field(default_factory=lambda: _id("card"))
    team: str
    agent: AgentName
    thread_id: str = Field(description="Release ID, incident ID or change ticket")
    kind: CardKind
    area: Area | None = Field(default=None, description="Which of the ten areas this card is about")
    title: str = Field(min_length=1, max_length=120)
    why: str = Field(
        min_length=1, max_length=200, description="One line: why this card is here now"
    )
    urgency: int = Field(ge=0, le=100)
    owner: str | None = Field(default=None, description="Hub user who owns the subject of the card")
    audience: list[str] = Field(
        default_factory=list, description="Hub users this card concerns (ranks it higher in Me)"
    )
    expires_at: datetime | None = Field(default=None, description="Card leaves the canvas after")
    parts: list[Part] = Field(default_factory=list, description="Body composed from the catalog")
    actions: list[CardAction] = Field(
        default_factory=lambda: [CardAction.open_detail, CardAction.pin, CardAction.watch]
    )
    part_issues: list[str] = Field(
        default_factory=list, description="Server-set: parts replaced by plain text, and why"
    )
    body: dict[str, Any] = Field(default_factory=dict)
    sources: list[Source] = Field(default_factory=list)
    pinned: bool = False
    hidden: bool = Field(default=False, description="Hidden from the canvas by a shared edit")
    version: int = Field(default=1, ge=1, description="Server-set: bumps on every change")
    private_edit_id: str | None = Field(
        default=None, description="Server-set: the viewer's own unshared edit shown on this card"
    )
    created_at: datetime = Field(default_factory=_now)

    @model_validator(mode="before")
    @classmethod
    def _compose_parts(cls, data: Any) -> Any:
        if not isinstance(data, dict) or "parts" not in data:
            return data
        raw = data["parts"]
        if not isinstance(raw, list):
            raw = []
        parts, issues = compose_parts(raw)
        previous = [i for i in data.get("part_issues") or [] if isinstance(i, str)]
        return data | {"parts": parts, "part_issues": list(dict.fromkeys(previous + issues))}

    @model_validator(mode="after")
    def _no_cardholder_data(self) -> "Card":
        if looks_like_pan(self.title) or looks_like_pan(self.why):
            raise ValueError("title or why looks like cardholder data")
        return self

    def is_expired(self, now: datetime | None = None) -> bool:
        return self.expires_at is not None and self.expires_at <= (now or _now())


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


class Visibility(StrEnum):
    private = "private"  # only the author sees it
    team = "team"  # everyone on the team canvas sees it


class EditStatus(StrEnum):
    preview = "preview"  # shown to the author only, not kept yet
    kept = "kept"  # the author's own view ("only you see this")
    shared = "shared"  # applied to the team canvas
    discarded = "discarded"  # thrown away before sharing
    undone = "undone"  # shared, then reverted
    review_requested = "review_requested"  # asked for a real-world action; sits with an approver
    empty = "empty"  # the assistant found nothing it was allowed to change


class AskRequest(BaseModel):
    """A person's words, plus what they clicked (nothing = the whole canvas)."""

    request: str = Field(min_length=1, max_length=MAX_REQUEST)
    selection: Selection | None = None


class CanvasEdit(BaseModel):
    """One request to the canvas assistant and what came of it. Versioned with author and words."""

    id: str = Field(default_factory=lambda: _id("edit"))
    team: str
    author: str
    request: str = Field(max_length=MAX_REQUEST)
    selection: Selection | None = None
    summary: str = Field(default="", max_length=280, description="What the assistant changed")
    ops: list[EditOp] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list, description="Changes dropped, and why")
    preview: list[Card] = Field(
        default_factory=list, description="The changed cards as they would look"
    )
    status: EditStatus = EditStatus.preview
    visibility: Visibility = Visibility.private
    model: str = Field(default="rules", description="Which assistant model answered")
    review_thread_id: str | None = Field(
        default=None, description="Set when the request became a review for an approver"
    )
    approver: str | None = None
    base_versions: dict[str, int] = Field(
        default_factory=dict, description="Card versions the edit was made against"
    )
    applied_versions: dict[str, int] = Field(
        default_factory=dict, description="Card versions created when shared"
    )
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class CardVersion(BaseModel):
    """Append-only history: every change to a card is a new row, never an update in place."""

    card_id: str
    version: int
    card: Card
    author: str = Field(description="Agent name or hub user who made this version")
    change: str = Field(description="e.g. agent.upsert, edit.share, edit.undo, pin, unpin")
    request: str | None = Field(default=None, description="The person's words, for edits")
    edit_id: str | None = None
    at: datetime = Field(default_factory=_now)


class CardNote(BaseModel):
    """A note on a card. Notes go straight to the team canvas."""

    id: str = Field(default_factory=lambda: _id("note"))
    team: str
    card_id: str
    author: str
    text: str = Field(min_length=1, max_length=500)
    created_at: datetime = Field(default_factory=_now)

    @model_validator(mode="after")
    def _no_cardholder_data(self) -> "CardNote":
        if looks_like_pan(self.text):
            raise ValueError("note looks like it holds cardholder data")
        return self


class NewNote(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class CanvasEvent(BaseModel):
    """Append-only log of what happened on a team's canvas, for history and time travel."""

    id: int | None = None
    team: str
    type: str = Field(description="Same names as LiveEvent types")
    actor: str
    subject_id: str | None = Field(default=None, description="Card, edit or note ID")
    payload: dict[str, Any] = Field(default_factory=dict)
    at: datetime = Field(default_factory=_now)


class OnCallSlot(BaseModel):
    role: str = Field(description="e.g. primary, secondary, incident commander")
    person: str
    handle: str | None = None
    until: datetime | None = None


class AreaInfo(BaseModel):
    id: Area
    label: str


class Briefing(BaseModel):
    """The strip across the top of the canvas."""

    headline: str
    detail: str | None = None
    card_id: str | None = Field(default=None, description="Briefing card this headline came from")
    at: datetime | None = None


class CanvasSnapshot(BaseModel):
    """Everything the single-screen team canvas needs in one read."""

    team: str
    team_name: str
    briefing: Briefing
    on_call: list[OnCallSlot]
    areas: list[AreaInfo]
    cards: list[Card] = Field(description="Unexpired cards, data refs resolved, most urgent first")
    viewer: str | None = Field(default=None, description="Whose private edits are overlaid")
    my_edits: list[CanvasEdit] = Field(
        default_factory=list, description="The viewer's kept, unshared edits"
    )
    notes: list[CardNote] = Field(default_factory=list, description="Recent team notes")
    generated_at: datetime = Field(default_factory=_now)
