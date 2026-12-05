from fastapi import APIRouter, HTTPException
from teamhub_shared import audit
from teamhub_shared.models import Card, CardNote, CardVersion, NewNote

from teamhub_api.deps import StoreDep, UserDep

router = APIRouter(prefix="/v1/cards", tags=["cards"])


@router.get("", response_model=list[Card])
async def list_cards(store: StoreDep, team: str | None = None) -> list[Card]:
    """Cards for the canvas, pinned first, then by urgency."""
    return await store.list_cards(team)


@router.post("", response_model=Card, status_code=201)
async def upsert_card(card: Card, store: StoreDep) -> Card:
    """Internal: agent workers post cards here in local mode. Production workers write to Aurora.

    Parts that fail the catalog check are stored as plain text and listed in ``part_issues``.
    """
    if card.part_issues:
        audit.record(
            card.agent, "card.parts_replaced", card.thread_id, {"issues": card.part_issues}
        )
    return await store.upsert_card(card)


@router.post("/validate", response_model=Card)
async def validate_card(card: Card) -> Card:
    """Dry run for agents: returns the card as it would be stored, with ``part_issues``."""
    return card


async def _card(store: StoreDep, card_id: str) -> Card:
    card = await store.get_card(card_id)
    if card is None:
        raise HTTPException(404, "card not found")
    return card


@router.post("/{card_id}/pin", response_model=Card)
async def pin_card(card_id: str, store: StoreDep, user: UserDep) -> Card:
    """Pins go straight to the team canvas."""
    card = await _card(store, card_id)
    audit.record(user, "card.pin", card.thread_id, {"card_id": card_id})
    return await store.save_card(
        card.model_copy(update={"pinned": True}), author=user, change="pin"
    )


@router.post("/{card_id}/unpin", response_model=Card)
async def unpin_card(card_id: str, store: StoreDep, user: UserDep) -> Card:
    card = await _card(store, card_id)
    audit.record(user, "card.unpin", card.thread_id, {"card_id": card_id})
    return await store.save_card(
        card.model_copy(update={"pinned": False}), author=user, change="unpin"
    )


@router.get("/{card_id}/versions", response_model=list[CardVersion])
async def card_versions(card_id: str, store: StoreDep) -> list[CardVersion]:
    """Every version of a card, oldest first, with who changed it and why."""
    await _card(store, card_id)
    return await store.card_versions(card_id)


@router.post("/{card_id}/notes", response_model=CardNote, status_code=201)
async def add_note(card_id: str, body: NewNote, store: StoreDep, user: UserDep) -> CardNote:
    """Notes go straight to the team canvas."""
    card = await _card(store, card_id)
    try:
        note = CardNote(team=card.team, card_id=card.id, author=user, text=body.text)
    except ValueError as exc:
        raise HTTPException(422, "The note looks like it holds a card number. Remove it.") from exc
    audit.record(user, "card.note", card.thread_id, {"card_id": card_id, "note_id": note.id})
    return await store.add_note(note)
