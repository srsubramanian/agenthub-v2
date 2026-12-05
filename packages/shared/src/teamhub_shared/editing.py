"""Apply validated edit ops to cards. Pure functions: no storage, no I/O."""

from pydantic import ValidationError

from teamhub_shared.edits import (
    AddPart,
    EditOp,
    HideCard,
    RemovePart,
    ReplacePart,
    RequestAction,
    SetArea,
    SetTitle,
    SetUrgency,
    ShowCard,
)
from teamhub_shared.models import Area, Card
from teamhub_shared.parts import MAX_PARTS


class EditConflict(ValueError):
    """An op no longer fits the card (e.g. the part it points at is gone)."""


def apply_op(card: Card, op: EditOp) -> Card:
    """Return a copy of ``card`` with one op applied. Raises EditConflict if it does not fit."""
    parts = list(card.parts)
    match op:
        case SetTitle(title=title):
            return card.model_copy(update={"title": title})
        case SetUrgency(urgency=urgency):
            return card.model_copy(update={"urgency": urgency})
        case SetArea(area=area):
            if area not in Area.__members__:
                raise EditConflict(f"unknown area {area!r}")
            return card.model_copy(update={"area": Area(area)})
        case ReplacePart(index=index, part=part):
            if index >= len(parts):
                raise EditConflict(f"card has no part {index}")
            parts[index] = part
            return card.model_copy(update={"parts": parts})
        case AddPart(index=index, part=part):
            if len(parts) >= MAX_PARTS:
                raise EditConflict(f"card already has {MAX_PARTS} parts")
            parts.insert(len(parts) if index is None else min(index, len(parts)), part)
            return card.model_copy(update={"parts": parts})
        case RemovePart(index=index):
            if index >= len(parts):
                raise EditConflict(f"card has no part {index}")
            del parts[index]
            return card.model_copy(update={"parts": parts})
        case HideCard():
            return card.model_copy(update={"hidden": True})
        case ShowCard():
            return card.model_copy(update={"hidden": False})
        case RequestAction():
            return card  # becomes a review; never changes the card
    raise EditConflict(f"unsupported op {op.op}")


def apply_ops(
    cards: dict[str, Card], ops: list[EditOp]
) -> tuple[dict[str, Card], list[EditOp], list[str]]:
    """Apply ops in order. Returns changed cards by ID, the ops that applied, and issues."""
    changed: dict[str, Card] = {}
    applied: list[EditOp] = []
    issues: list[str] = []
    for op in ops:
        current = changed.get(op.card_id) or cards.get(op.card_id)
        if current is None:
            issues.append(f"{op.op}: card {op.card_id} is not on this canvas")
            continue
        try:
            # Re-validate the whole card: model_copy skips validators (frame limits, PAN guard).
            updated = Card.model_validate(apply_op(current, op).model_dump())
        except EditConflict as exc:
            issues.append(f"{op.op}: {exc}")
            continue
        except ValidationError as exc:
            issues.append(f"{op.op}: {exc.errors()[0]['msg']}")
            continue
        applied.append(op)
        if not isinstance(op, RequestAction):
            changed[op.card_id] = updated
    return changed, applied, issues
