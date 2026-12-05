"""The card parts catalog: the only building blocks an agent may compose a card body from.

Agents describe a card body as declarative JSON (a list of parts). The server validates every part
against this catalog. A part that fails validation is never dropped silently and never breaks the
card: it is replaced by a plain-text part carrying the agent's own ``fallback`` text (or a neutral
notice), and the problem is listed in ``Card.part_issues``.

Rules the catalog enforces:

- Fixed vocabulary: ``type`` must be one of the parts below; unknown types fall back to text.
- Size limits so one card cannot take over the screen (rows, points, items, text length).
- Data by reference: numbers and series may come from an approved query (``data_ref``) instead of
  being inlined. Query names must be in :mod:`teamhub_shared.queries`.
- Fixed actions: the action bar only offers :class:`CardAction` values. None of them changes an
  external system; anything that would is a Review, never a card button.
- No cardholder data: any string that looks like a card number (13 to 19 digits passing Luhn)
  rejects the part.
"""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from teamhub_shared.queries import QueryRef

MAX_PARTS = 8
MAX_TEXT = 280
MAX_ROWS = 12
MAX_COLUMNS = 6
MAX_ITEMS = 10
MAX_POINTS = 120

Text = Annotated[str, Field(max_length=MAX_TEXT)]
Short = Annotated[str, Field(max_length=80)]


class Tone(StrEnum):
    """Meaning, not colour. The web maps tones to colours that also differ in lightness."""

    neutral = "neutral"
    good = "good"
    warn = "warn"
    bad = "bad"
    info = "info"


class Status(StrEnum):
    ok = "ok"
    warn = "warn"
    fail = "fail"
    pending = "pending"
    unknown = "unknown"


class CardAction(StrEnum):
    """The fixed action list. Hub-side only: none of these changes a system of record."""

    open_detail = "open_detail"  # drill into the side panel
    pin = "pin"  # keep this card on the team canvas
    watch = "watch"  # notify me when this card changes
    ask_owner = "ask_owner"  # open a question to the card owner
    open_source = "open_source"  # follow the first source link
    acknowledge = "acknowledge"  # I have seen this; lowers its urgency for me


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fallback: Text | None = Field(
        default=None, description="Plain text shown if this part cannot be rendered"
    )


class StatPart(_Part):
    """One number with a label, e.g. 'Auth rate 97.2% (-0.4)'."""

    type: Literal["stat"] = "stat"
    label: Short
    value: float | str | None = None
    unit: Annotated[str, Field(max_length=12)] | None = None
    delta: float | None = None
    tone: Tone = Tone.neutral
    data_ref: QueryRef | None = None

    @model_validator(mode="after")
    def _value_or_ref(self) -> "StatPart":
        if self.value is None and self.data_ref is None:
            raise ValueError("stat needs a value or a data_ref")
        return self


class SparklinePart(_Part):
    """A small trend line. Points are inline or come from an approved query."""

    type: Literal["sparkline"] = "sparkline"
    label: Short
    points: list[float] | None = Field(default=None, max_length=MAX_POINTS)
    unit: Annotated[str, Field(max_length=12)] | None = None
    threshold: float | None = Field(default=None, description="Draw a line at this value")
    data_ref: QueryRef | None = None

    @model_validator(mode="after")
    def _points_or_ref(self) -> "SparklinePart":
        if not self.points and self.data_ref is None:
            raise ValueError("sparkline needs points or a data_ref")
        return self


class TablePart(_Part):
    type: Literal["table"] = "table"
    columns: list[Short] = Field(min_length=1, max_length=MAX_COLUMNS)
    rows: list[list[str | float | int | None]] = Field(default_factory=list, max_length=MAX_ROWS)

    @model_validator(mode="after")
    def _row_width(self) -> "TablePart":
        if any(len(r) != len(self.columns) for r in self.rows):
            raise ValueError("every row needs one cell per column")
        return self


class TimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at: datetime
    label: Text
    tone: Tone = Tone.neutral


class TimelinePart(_Part):
    type: Literal["timeline"] = "timeline"
    events: list[TimelineEvent] = Field(min_length=1, max_length=MAX_ITEMS)


class StatusItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Short
    status: Status
    detail: Text | None = None


class StatusListPart(_Part):
    """Gates, checks, environments: a list of labelled statuses."""

    type: Literal["status_list"] = "status_list"
    title: Short | None = None
    items: list[StatusItem] = Field(min_length=1, max_length=MAX_ITEMS)


class PersonPart(_Part):
    """A person by name and role. Hub handle only: no phone numbers or personal emails."""

    type: Literal["person"] = "person"
    name: Short
    role: Short
    handle: Short | None = Field(default=None, description="Hub user id, e.g. 'priya.n'")


class CalloutPart(_Part):
    type: Literal["callout"] = "callout"
    tone: Tone = Tone.info
    text: Text


class DiffRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: Short
    before: Short | None = None
    after: Short | None = None


class DiffPart(_Part):
    """What changed, e.g. a config or a version between environments."""

    type: Literal["diff"] = "diff"
    rows: list[DiffRow] = Field(min_length=1, max_length=MAX_ITEMS)


class ProgressPart(_Part):
    type: Literal["progress"] = "progress"
    label: Short
    done: float = Field(ge=0)
    total: float = Field(gt=0)
    tone: Tone = Tone.neutral


class CountdownPart(_Part):
    """Time to (or since) a moment, e.g. a release window opening."""

    type: Literal["countdown"] = "countdown"
    label: Short
    at: datetime


class TextPart(_Part):
    type: Literal["text"] = "text"
    text: Text


class FindingSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    system: Short
    ref: Annotated[str, Field(min_length=1, max_length=200)]


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Text
    sources: list[FindingSource] = Field(min_length=1, max_length=5)


class FindingsPart(_Part):
    """What Claude found when it looked further after the rules had decided the card.

    A hint, always shown with a fixed label saying so: it is not checked by rules and changes
    nothing else on the card. Only an agent's investigate step writes it; people and chat cannot.
    """

    type: Literal["findings"] = "findings"
    items: list[Finding] = Field(min_length=1, max_length=3)


class ActionBarPart(_Part):
    type: Literal["action_bar"] = "action_bar"
    actions: list[CardAction] = Field(min_length=1, max_length=4)


Part = Annotated[
    StatPart
    | SparklinePart
    | TablePart
    | TimelinePart
    | StatusListPart
    | PersonPart
    | CalloutPart
    | DiffPart
    | ProgressPart
    | CountdownPart
    | TextPart
    | FindingsPart
    | ActionBarPart,
    Field(discriminator="type"),
]

PART_TYPES: tuple[str, ...] = (
    "stat",
    "sparkline",
    "table",
    "timeline",
    "status_list",
    "person",
    "callout",
    "diff",
    "progress",
    "countdown",
    "text",
    "findings",
    "action_bar",
)

# Parts only an agent may write. A person or the chat bar can remove one from their own view, but
# cannot add or rewrite it, so "Claude's findings" on a card always came from an investigate step.
AGENT_ONLY_PARTS = frozenset({"findings"})

part_adapter: TypeAdapter[Part] = TypeAdapter(Part)

# --- Sensitive data guard -------------------------------------------------------------------------

_DIGIT_RUN = re.compile(r"(?:\d[ -]?){13,19}")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def looks_like_pan(text: str) -> bool:
    """True if the text holds a 13 to 19 digit run that passes the Luhn check."""
    for match in _DIGIT_RUN.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            return True
    return False


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_SECRETS = re.compile(
    r"(?i)(bearer\s+|(?:token|password|passwd|secret|api[_-]?key|otp|code)\s*[=:]\s*)\S+"
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_LONG_DIGITS = re.compile(r"\d[\d -]{11,}\d")


def redact_secrets(text: str) -> str:
    """Replace anything that looks like a credential value (token=..., Bearer ...)."""
    return _SECRETS.sub(lambda m: m.group(1) + "[redacted]", text)


def scrub(text: str, limit: int = MAX_TEXT) -> str:
    """Make test output safe for a card: no colour codes, secrets, emails or card numbers."""
    text = _ANSI.sub("", text)
    text = _SECRETS.sub(lambda m: m.group(1) + "[redacted]", text)
    text = _EMAIL.sub("[email]", text)
    if looks_like_pan(text):
        text = _LONG_DIGITS.sub("[number]", text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list | tuple):
        return [s for v in value for s in _strings(v)]
    return []


# --- Validation with plain-text fallback ----------------------------------------------------------

NEUTRAL_FALLBACK = "Part of this card could not be shown."


def _fallback_for(raw: Any) -> TextPart:
    text = raw.get("fallback") if isinstance(raw, dict) else None
    if not isinstance(text, str) or not text.strip() or looks_like_pan(text):
        text = NEUTRAL_FALLBACK
    return TextPart(text=text[:MAX_TEXT], fallback=None)


def _first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    loc = ".".join(str(p) for p in err["loc"])
    return f"{loc}: {err['msg']}" if loc else err["msg"]


def compose_parts(raw_parts: list[Any]) -> tuple[list[Part], list[str]]:
    """Validate an agent's raw parts against the catalog.

    Returns the parts to store (invalid ones replaced by plain text) and a list of issues, one per
    replaced or dropped part, for the audit log.
    """
    parts: list[Part] = []
    issues: list[str] = []
    if len(raw_parts) > MAX_PARTS:
        issues.append(f"{len(raw_parts) - MAX_PARTS} part(s) over the limit of {MAX_PARTS} dropped")
        raw_parts = raw_parts[:MAX_PARTS]
    for i, raw in enumerate(raw_parts):
        if isinstance(raw, BaseModel):
            raw = raw.model_dump(mode="json")
        kind = raw.get("type") if isinstance(raw, dict) else None
        if any(looks_like_pan(s) for s in _strings(raw)):
            issues.append(f"part {i} ({kind}): looks like cardholder data, replaced")
            parts.append(TextPart(text="Removed: this part looked like cardholder data."))
            continue
        if kind not in PART_TYPES:
            issues.append(f"part {i}: unknown part type {kind!r}")
            parts.append(_fallback_for(raw))
            continue
        try:
            parts.append(part_adapter.validate_python(raw))
        except ValidationError as exc:
            issues.append(f"part {i} ({kind or 'unknown'}): {_first_error(exc)}")
            parts.append(_fallback_for(raw))
    return parts, issues


def catalog_schema() -> dict[str, Any]:
    """JSON schema of the catalog, published to agents (REST and MCP)."""
    return part_adapter.json_schema()
