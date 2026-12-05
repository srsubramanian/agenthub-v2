"""Models that cross a process or network boundary. Source of truth for the API contract."""

from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from teamhub_shared.edits import MAX_REQUEST, EditOp, ReviewAction, Selection
from teamhub_shared.parts import (
    CardAction,
    Part,
    compose_parts,
    looks_like_pan,
    redact_secrets,
    scrub,
)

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
    incident = "incident"  # the incident orchestrator: composes one card from specialists
    assistant = "assistant"  # the canvas assistant answering a person's request


class CardKind(StrEnum):
    briefing = "briefing"
    release_slipping = "release_slipping"
    go_no_go = "go_no_go"
    live_window = "live_window"
    incident = "incident"
    info = "info"
    validation = "validation"  # a prod validation run, or one that didn't run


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
    workstream: str | None = Field(
        default=None,
        description="Workstream inside the area (e.g. vuln-break-fixes); none = the area's first",
    )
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
    approver_role: str | None = Field(
        default=None,
        description="Why it is them: release_manager, on_call_lead or incident_lead "
        "(teamhub_shared.approvers); None when the action has no decided route",
    )
    draft: dict[str, Any]
    reason: str
    allowed: list[str] = Field(default_factory=lambda: ["approve", "edit", "reject"])


class ReviewDecision(BaseModel):
    """What the approver sends back; resumes the paused run."""

    decision: str = Field(pattern="^(approve|edit|reject)$")
    reviewer: str
    edited_draft: dict[str, Any] | None = None
    comment: str | None = None


class AgentReview(BaseModel):
    """An agent worker asks the hub to put its paused run's review in the approver's inbox."""

    team: str
    agent: AgentName
    request: ReviewRequest
    title: str | None = Field(default=None, max_length=200, description="Defaults to the reason")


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


WorkstreamId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,47}$")]


class Workstream(BaseModel):
    """A slice of an area that one person owns, e.g. vulnerability break-fixes inside Security.

    The owner's canvas opens on this area. Anyone may claim an unowned workstream; it takes effect
    at once and the team lead is told and can undo it. Only the owner changes the workstream's
    cards on the team canvas; everyone else can ask, watch and add notes.
    """

    id: WorkstreamId
    team: str
    area: Area
    label: str = Field(min_length=1, max_length=60)
    owner: str | None = None
    backup: str | None = None
    claimed_at: datetime | None = Field(default=None, description="Server-set when claimed")


class AreaInfo(BaseModel):
    id: Area
    label: str
    workstreams: list[Workstream] = Field(
        default_factory=list, description="Owned slices of the area, first is the default"
    )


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
    lead: str | None = Field(default=None, description="Team lead: told about claims, can undo")
    break_in_urgency: int = Field(
        default=85,
        ge=0,
        le=100,
        description="Cards at or above this score break into every view, owner or not",
    )
    generated_at: datetime = Field(default_factory=_now)


# --- Prod validation (see docs/prod-validation.md) -----------------------------------------------

MAX_FAILURES = 20
MAX_ARTIFACT_BYTES = 50 * 1024 * 1024


def _no_parent_dirs(key: str) -> str:
    if ".." in key or key.startswith("/"):
        raise ValueError("artifact key may not contain '..' or start with '/'")
    return key


ArtifactKey = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9._/-]{1,300}$"), AfterValidator(_no_parent_dirs)
]


class ValidationTrigger(StrEnum):
    schedule = "schedule"
    release = "release"
    manual = "manual"


class ValidationStatus(StrEnum):
    passed = "passed"
    flaky = "flaky"  # everything passed, some only on retry
    failed = "failed"
    not_run = "not_run"


class NotRunReason(StrEnum):
    login_failed = "login_failed"  # most likely the saved session expired and needs a new OTP
    machine_error = "machine_error"
    missed = "missed"  # set by the hub: no result arrived for a scheduled run
    other = "other"


class ValidationFailure(BaseModel):
    title: str = Field(min_length=1, max_length=200, description="Test title path")
    file: str | None = Field(default=None, max_length=200, description="Spec file, relative")
    error: str | None = Field(default=None, description="First line of the error, scrubbed")
    artifacts: list[ArtifactKey] = Field(
        default_factory=list, max_length=5, description="S3 keys of screenshots and traces"
    )

    @field_validator("title", "file", "error")
    @classmethod
    def _scrub(cls, value: str | None) -> str | None:
        return None if value is None else scrub(value)


class ValidationResult(BaseModel):
    """One run of a validation suite, as the Playwright reporter posts it."""

    team: str = Field(min_length=1, max_length=64)
    suite: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$", description="e.g. prod-validation")
    suite_version: str = Field(min_length=1, max_length=40, description="Tag or commit")
    environment: Literal["prod"] = "prod"
    trigger: ValidationTrigger = ValidationTrigger.manual
    release_id: str | None = Field(default=None, max_length=64, description="For release runs")
    scheduled_for: datetime | None = Field(
        default=None, description="The schedule slot this run answers; the hub matches it if unset"
    )
    machine: str = Field(min_length=1, max_length=64, description="Runner label, not a hostname")
    started_at: datetime
    finished_at: datetime
    outcome: Literal["completed", "not_run"] = "completed"
    not_run_reason: NotRunReason | None = None
    total: int = Field(default=0, ge=0)
    passed: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    flaky: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    failures: list[ValidationFailure] = Field(default_factory=list, max_length=MAX_FAILURES)
    report_url: str | None = Field(
        default=None, max_length=500, pattern=r"^https://", description="Where the HTML report is"
    )
    report_key: ArtifactKey | None = Field(
        default=None, description="S3 key of the zipped HTML report, from an upload grant"
    )

    def artifact_keys(self) -> list[str]:
        keys = [k for f in self.failures for k in f.artifacts]
        return ([self.report_key] if self.report_key else []) + keys

    @model_validator(mode="after")
    def _consistent(self) -> "ValidationResult":
        if self.finished_at < self.started_at:
            raise ValueError("finished_at is before started_at")
        if self.trigger == ValidationTrigger.release and not self.release_id:
            raise ValueError("a release run needs release_id")
        if self.outcome == "not_run":
            if self.not_run_reason is None or self.not_run_reason == NotRunReason.missed:
                raise ValueError("a run that did not run needs not_run_reason (not 'missed')")
        elif self.passed + self.failed + self.flaky + self.skipped != self.total:
            raise ValueError("passed + failed + flaky + skipped must equal total")
        if self.failed and not self.failures:
            raise ValueError("failed tests need at least one entry in failures")
        return self

    @property
    def status(self) -> ValidationStatus:
        if self.outcome == "not_run":
            return ValidationStatus.not_run
        if self.failed:
            return ValidationStatus.failed
        if self.flaky:
            return ValidationStatus.flaky
        return ValidationStatus.passed


class ValidationRun(BaseModel):
    """A stored result. Append-only: a re-run is a new row, never an update."""

    id: str = Field(default_factory=lambda: _id("vrun"))
    thread_id: str
    status: ValidationStatus
    result: ValidationResult
    submitted_by: str
    card_id: str
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ValidationSchedule(BaseModel):
    """When a suite is expected to run, so the hub can tell when it didn't. Kept in config."""

    team: str
    suite: str
    times: list[str] = Field(min_length=1, description="Local times, e.g. ['07:00', '19:00']")
    timezone: str = "UTC"
    weekdays_only: bool = True
    grace_minutes: int = Field(default=60, ge=5, le=720)
    owner: str | None = Field(default=None, description="Who looks after the suite and machine")
    machine: str | None = Field(default=None, description="Where it is expected to run")

    @field_validator("times")
    @classmethod
    def _hhmm(cls, values: list[str]) -> list[str]:
        for v in values:
            time.fromisoformat(v)
        return values

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        ZoneInfo(value)
        return value

    def slots(self, now: datetime, lookback: timedelta = timedelta(hours=24)) -> list[datetime]:
        """Slots (UTC) in ``[now - lookback, now]``, oldest first."""
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        found = []
        for days_back in range(lookback.days + 2):
            day: date = local_now.date() - timedelta(days=days_back)
            if self.weekdays_only and day.weekday() >= 5:
                continue
            for t in self.times:
                slot = datetime.combine(day, time.fromisoformat(t), tz).astimezone(UTC)
                if now - lookback <= slot <= now:
                    found.append(slot)
        return sorted(found)


class ArtifactFile(BaseModel):
    """A file the suite wants to upload: a screenshot, a trace or the zipped report."""

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
    content_type: Literal[
        "image/png", "image/jpeg", "application/zip", "application/json", "video/webm"
    ]
    size: int = Field(gt=0, le=MAX_ARTIFACT_BYTES)


class UploadRequest(BaseModel):
    team: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    suite: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    files: list[ArtifactFile] = Field(min_length=1, max_length=50)


class PresignedUpload(BaseModel):
    name: str
    key: str
    url: str = Field(description="Short-lived presigned PUT URL")
    headers: dict[str, str] = Field(description="Headers the PUT must send, exactly")


class UploadGrant(BaseModel):
    """Where to put each file. The machine never holds AWS credentials."""

    upload_id: str
    prefix: str
    expires_at: datetime
    files: list[PresignedUpload]


# --- Hub runner (see docs/hub-runner.md) ----------------------------------------------------------

RUNNER_NAME = r"^[a-z0-9][a-z0-9._-]{0,63}$"
SKILL_NAME = r"^[a-z0-9][a-z0-9-]{0,40}$"
SEMVER = r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$"
DIGEST = r"^sha256:[0-9a-f]{64}$"


class SkillManifest(BaseModel):
    """``skill.json`` in a runner skill's version folder. A published version never changes: a fix
    is a new version, and the content digest proves which bytes ran."""

    name: str = Field(pattern=SKILL_NAME)
    version: str = Field(pattern=SEMVER, description="Semantic version, e.g. 1.1.0")
    mode: Literal["read", "change"] = "read"
    description: str = Field(max_length=400)
    entry: str = Field(pattern=r"^[A-Za-z0-9_.-]+\.py$", description="Script in the same folder")
    inputs: dict[str, str] = Field(default_factory=dict, description="Input name -> meaning")
    outputs: list[str] = Field(default_factory=list, description="Keys the result may carry")
    timeout_seconds: int = Field(default=20, ge=1, le=600)
    changes: str | None = Field(default=None, max_length=280, description="What's new in it")


class SkillRef(BaseModel):
    """A pinned skill: name, exact version and content digest."""

    name: str = Field(pattern=SKILL_NAME)
    version: str = Field(pattern=SEMVER)
    digest: str = Field(pattern=DIGEST)

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"


class SkillVersionInfo(SkillRef):
    """What the hub's registry says about one version."""

    mode: Literal["read", "change"]
    description: str
    changes: str | None = None
    default: bool = Field(description="The version a request gets when it names none")
    allowed: bool = Field(description="False once a version is withdrawn")


class RunnerHello(BaseModel):
    """First message a runner sends after it connects (outbound) to the hub."""

    runner: str = Field(pattern=RUNNER_NAME, description="A label, e.g. 'subra-mac'")
    owner: str = Field(min_length=1, max_length=64, description="Hub user the runner acts for")
    version: str = Field(max_length=20, description="Version of the runner program itself")
    skills: list[SkillRef] = Field(default_factory=list, description="Skill versions it holds")


class RunnerInfo(RunnerHello):
    connected_at: datetime = Field(default_factory=_now)


class NewRunRequest(BaseModel):
    """A person asks for a skill to run on their own runner. No version = the registry default."""

    team: str = Field(min_length=1, max_length=64)
    skill: str = Field(pattern=SKILL_NAME)
    version: str | None = Field(default=None, pattern=SEMVER)
    inputs: dict[str, str] = Field(default_factory=dict, max_length=10)


class RunRequest(BaseModel):
    """Hub to runner. Names a pinned skill version and its digest, never a command."""

    id: str = Field(default_factory=lambda: _id("rreq"))
    team: str
    skill: SkillRef
    inputs: dict[str, str]
    requested_by: str
    runner: str
    thread_id: str
    card_id: str
    expires_at: datetime
    status: str = Field(default="sent", description="sent, confirmed, declined, rejected, done")


class RunAck(BaseModel):
    """Runner to hub: what the person (or the runner's own checks) decided."""

    request_id: str
    decision: Literal["confirmed", "declined", "rejected"]
    reason: str | None = Field(default=None, max_length=200)


class RunOutcome(BaseModel):
    """Runner to hub: what came back, and exactly which skill version and digest produced it.
    Output is a flat dict of short values, never raw logs."""

    request_id: str
    skill: SkillRef
    status: Literal["ok", "error", "timeout"]
    output: dict[str, str | int | bool | None] = Field(default_factory=dict, max_length=20)
    message: str | None = Field(default=None, max_length=280)
    duration_ms: int = Field(ge=0)

    @field_validator("message")
    @classmethod
    def _scrub_message(cls, value: str | None) -> str | None:
        return None if value is None else scrub(value)

    @field_validator("output")
    @classmethod
    def _scrub_output(cls, value: dict) -> dict:
        return {k[:40]: scrub(v, 120) if isinstance(v, str) else v for k, v in value.items()}


class RunnerMessage(BaseModel):
    """Envelope for every WebSocket message between the hub and a runner."""

    type: Literal["hello", "request", "ack", "result", "error"]
    payload: dict[str, Any] = Field(default_factory=dict)


# --- event layer (docs/event-layer.md; buses in teamhub_shared.events) -------------------------


class EventType(StrEnum):
    """What happened. Doubles as the EventBridge ``detail-type``."""

    build_failed = "BuildFailed"
    build_passed = "BuildPassed"
    test_run_finished = "TestRunFinished"
    deploy_finished = "DeployFinished"
    ticket_moved = "TicketMoved"
    alert_fired = "AlertFired"
    alert_resolved = "AlertResolved"
    review_decided = "ReviewDecided"  # the hub itself: an approver decided an agent's review
    # Emitted inside the hub by an agent's rules (or the dispatcher), never accepted from outside:
    incident_suspected = "IncidentSuspected"  # Ops watch: an alert with a recent production change
    incident_opened = "IncidentOpened"  # the dispatcher: the incident card is on the canvas
    incident_closed = "IncidentClosed"  # Ops watch: the alert behind an incident resolved


def _not_an_incident_id(value: str) -> str:
    if value.startswith("INC-"):
        raise ValueError("INC- is the hub's own prefix for incident threads")
    return value


AlertId = Annotated[str, Field(min_length=1, max_length=100), AfterValidator(_not_an_incident_id)]


class BuildData(BaseModel):
    pipeline: str
    run_id: str
    branch: str
    commit: str | None = None
    failed_step: str | None = None
    url: str | None = None
    change_id: str | None = Field(
        default=None, description="Change ticket the branch ships, when the adapter knows it"
    )


class TestRunData(BaseModel):
    __test__ = False  # not a pytest class

    suite: str
    run_id: str
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    branch: str | None = None
    url: str | None = None
    change_id: str | None = None


class DeployData(BaseModel):
    service: str = Field(max_length=80)
    version: str = Field(max_length=80)
    environment: str = Field(max_length=40)
    status: Literal["succeeded", "failed", "rolled_back"]
    change_id: str | None = None


class TicketData(BaseModel):
    key: str
    to_status: str
    from_status: str | None = None
    change_id: str | None = Field(default=None, description="Set when the ticket is a change")


class AlertData(BaseModel):
    alert_id: AlertId
    severity: Literal["sev1", "sev2", "sev3", "sev4"]
    title: str = Field(max_length=200)
    service: str | None = Field(default=None, max_length=80)


class IncidentData(BaseModel):
    alert_id: AlertId
    severity: Literal["sev1", "sev2", "sev3", "sev4"]
    title: str = Field(max_length=200)
    service: str | None = Field(default=None, max_length=80)
    fired_at: datetime | None = None
    change_id: str | None = Field(
        default=None, description="The nearest possible related change, if there is one"
    )
    reasons: list[str] = Field(default_factory=list, max_length=5)


class ReviewDecidedData(BaseModel):
    agent: AgentName
    review_id: str
    action: str
    decision: Literal["approve", "edit", "reject"]
    reviewer: str
    draft: dict[str, Any] | None = Field(
        default=None,
        description="The draft the approver saw; the worker resumes only a run paused on it",
    )
    comment: str | None = None
    edited_draft: dict[str, Any] | None = None


DATA_MODELS: dict[EventType, type[BaseModel]] = {
    EventType.build_failed: BuildData,
    EventType.build_passed: BuildData,
    EventType.test_run_finished: TestRunData,
    EventType.deploy_finished: DeployData,
    EventType.ticket_moved: TicketData,
    EventType.alert_fired: AlertData,
    EventType.alert_resolved: AlertData,
    EventType.review_decided: ReviewDecidedData,
    EventType.incident_suspected: IncidentData,
    EventType.incident_opened: IncidentData,
    EventType.incident_closed: IncidentData,
}

HUB_SOURCE = "hub"  # the hub's own name as an event source; refused from outside callers

# Only the hub itself creates these. The events API refuses them from any outside caller.
HUB_ONLY_EVENTS = frozenset(
    {
        EventType.review_decided,
        EventType.incident_suspected,
        EventType.incident_opened,
        EventType.incident_closed,
    }
)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


class HubEvent(BaseModel):
    """Something happened in a system the team watches, in one shape for every agent."""

    type: EventType
    source: str = Field(
        pattern=r"^[a-z][a-z0-9_-]{1,31}$",
        description="Which system said so, by kind: ci, change, alerts, jira, tests, hub",
    )
    raw_id: str = Field(
        min_length=1, max_length=200, description="The source's own ID for this occurrence"
    )
    team: str = Field(min_length=1, max_length=64)
    ref: str = Field(
        min_length=1,
        max_length=120,
        description="What the event is about: change ticket, release, incident or run ID",
    )
    occurred_at: datetime
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    data: dict[str, Any] = Field(
        default_factory=dict, description="Typed by `type`; see DATA_MODELS"
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def key(self) -> str:
        """Idempotency key: the same occurrence from the same source is one event."""
        return f"{self.source}:{self.raw_id}"

    @model_validator(mode="after")
    def _check(self) -> "HubEvent":
        typed = DATA_MODELS[self.type].model_validate(self.data)
        self.data = typed.model_dump(mode="json", exclude_none=True)
        if self.type not in HUB_ONLY_EVENTS:
            # Text from outside systems ends up on cards, in prompts and in the audit log.
            self.data = _redact(self.data)
        if any(looks_like_pan(s) for s in [self.ref, self.raw_id, *_strings(self.data)]):
            raise ValueError("event looks like it holds cardholder data")
        return self

    def payload(self) -> Any:
        """``data`` as its typed model (BuildData, DeployData, ...)."""
        return DATA_MODELS[self.type].model_validate(self.data)

    def change_id(self) -> str | None:
        """The change ticket this event concerns, if the adapter linked one."""
        return self.data.get("change_id")


class EventAccepted(BaseModel):
    key: str
    duplicate: bool = Field(description="True when this key was seen before; nothing was woken")
