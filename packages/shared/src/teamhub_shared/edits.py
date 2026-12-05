"""Canvas edits: the small, validated changes a person asks the canvas assistant for.

A person asks in words (chat bar) or about one selected item (click-and-ask). The assistant answers
with a short list of edit ops. The server checks every op on its own: an op that is malformed,
outside the selection, over the limits or carrying cardholder data is dropped and listed in
``issues``; the rest are applied to copies of the cards to build a preview.

Edit ops change how a card looks on the hub (title, urgency, area, body parts, hidden). They never
touch the frame fields that say where a card came from (agent, thread, sources, owner, kind), and
they never change a system of record. Real-world actions (hold a release, roll back, page someone,
post a status update) are ``request_action`` ops, which become a Review for a named approver.
"""

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from teamhub_shared.parts import (
    AGENT_ONLY_PARTS,
    MAX_PARTS,
    ActionBarPart,
    Part,
    _strings,
    looks_like_pan,
)

MAX_OPS = 10
MAX_REQUEST = 500


class ReviewAction(StrEnum):
    """Real-world actions a person may ask for. Each becomes a Review; none runs directly."""

    hold_release = "hold_release"
    rollback = "rollback"
    page_on_call = "page_on_call"
    post_status_update = "post_status_update"


def _not_agent_only(part: Any) -> Any:
    if part.type in AGENT_ONLY_PARTS:
        raise ValueError(f"only an agent writes a {part.type} part")
    return part


# A part a person or the chat bar may put on a card: anything in the catalog but agent-only parts.
EditablePart = Annotated[Part, AfterValidator(_not_agent_only)]


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str = Field(min_length=1, max_length=64)


class SetTitle(_Op):
    op: Literal["set_title"] = "set_title"
    title: str = Field(min_length=1, max_length=120)


class SetUrgency(_Op):
    op: Literal["set_urgency"] = "set_urgency"
    urgency: int = Field(ge=0, le=100)


class SetArea(_Op):
    op: Literal["set_area"] = "set_area"
    area: str = Field(description="One of the ten area ids")


class ReplacePart(_Op):
    op: Literal["replace_part"] = "replace_part"
    index: int = Field(ge=0, lt=MAX_PARTS)
    part: EditablePart


class AddPart(_Op):
    op: Literal["add_part"] = "add_part"
    part: EditablePart
    index: int | None = Field(default=None, ge=0, le=MAX_PARTS, description="Default: at the end")


class RemovePart(_Op):
    op: Literal["remove_part"] = "remove_part"
    index: int = Field(ge=0, lt=MAX_PARTS)


class HideCard(_Op):
    op: Literal["hide_card"] = "hide_card"


class ShowCard(_Op):
    op: Literal["show_card"] = "show_card"


class RequestAction(_Op):
    """Ask a named approver to take a real-world action. Never executed by the hub directly."""

    op: Literal["request_action"] = "request_action"
    action: ReviewAction
    reason: str = Field(min_length=1, max_length=200)


EditOp = Annotated[
    SetTitle
    | SetUrgency
    | SetArea
    | ReplacePart
    | AddPart
    | RemovePart
    | HideCard
    | ShowCard
    | RequestAction,
    Field(discriminator="op"),
]

OP_NAMES: tuple[str, ...] = (
    "set_title",
    "set_urgency",
    "set_area",
    "replace_part",
    "add_part",
    "remove_part",
    "hide_card",
    "show_card",
    "request_action",
)

op_adapter: TypeAdapter[EditOp] = TypeAdapter(EditOp)

# Ops that only touch one part may be used when a single part is selected.
PART_OPS = frozenset({"replace_part", "remove_part"})


class Selection(BaseModel):
    """What the person clicked before asking. No selection means the whole canvas."""

    model_config = ConfigDict(extra="forbid")

    card_id: str | None = Field(default=None, max_length=64)
    part_index: int | None = Field(default=None, ge=0, lt=MAX_PARTS)


def _first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    loc = ".".join(str(p) for p in err["loc"])
    return f"{loc}: {err['msg']}" if loc else err["msg"]


def parse_ops(raw_ops: Any, selection: Selection | None) -> tuple[list[EditOp], list[str]]:
    """Validate raw ops one by one and keep only those inside the selection.

    Returns the ops to apply and one issue per dropped op.
    """
    if not isinstance(raw_ops, list):
        return [], ["the assistant did not return a list of changes"]
    ops: list[EditOp] = []
    issues: list[str] = []
    if len(raw_ops) > MAX_OPS:
        issues.append(f"{len(raw_ops) - MAX_OPS} change(s) over the limit of {MAX_OPS} dropped")
        raw_ops = raw_ops[:MAX_OPS]
    actions = 0
    for i, raw in enumerate(raw_ops):
        name = raw.get("op") if isinstance(raw, dict) else None
        if any(looks_like_pan(s) for s in _strings(raw)):
            issues.append(f"change {i} ({name}): looked like cardholder data, dropped")
            continue
        try:
            op = op_adapter.validate_python(raw)
        except ValidationError as exc:
            issues.append(f"change {i} ({name or 'unknown'}): {_first_error(exc)}")
            continue
        if isinstance(op, ReplacePart | AddPart) and isinstance(op.part, ActionBarPart):
            issues.append(f"change {i} ({op.op}): action bars come from the card's agent, dropped")
            continue
        problem = scope_problem(op, selection)
        if problem:
            issues.append(f"change {i} ({op.op}): {problem}")
            continue
        if isinstance(op, RequestAction):
            actions += 1
            if actions > 1:
                issues.append(f"change {i} (request_action): one review per request, dropped")
                continue
        ops.append(op)
    return ops, issues


def scope_problem(op: EditOp, selection: Selection | None) -> str | None:
    """Click-and-ask edits may only touch what was selected."""
    if selection is None or selection.card_id is None:
        return None
    if op.card_id != selection.card_id:
        return "outside the selected card"
    if selection.part_index is None or isinstance(op, RequestAction):
        return None
    if op.op not in PART_OPS:
        return "only the selected part may change"
    if getattr(op, "index", None) != selection.part_index:
        return "outside the selected part"
    return None
