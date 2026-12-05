from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from teamhub_shared import audit
from teamhub_shared.models import Card

from teamhub_api.store import MemoryStore, get_store

router = APIRouter(prefix="/v1/cards", tags=["cards"])
Store = Annotated[MemoryStore, Depends(get_store)]


@router.get("", response_model=list[Card])
async def list_cards(store: Store, team: str | None = None) -> list[Card]:
    """Cards for the canvas, pinned first, then by urgency."""
    return store.list_cards(team)


@router.post("", response_model=Card, status_code=201)
async def upsert_card(card: Card, store: Store) -> Card:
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


@router.post("/{card_id}/pin", response_model=Card)
async def pin_card(
    card_id: str, store: Store, x_teamhub_user: Annotated[str, Header()] = "anonymous"
) -> Card:
    card = store.get_card(card_id)
    if card is None:
        raise HTTPException(404, "card not found")
    card = card.model_copy(update={"pinned": True})
    audit.record(x_teamhub_user, "card.pin", card.thread_id, {"card_id": card_id})
    return await store.upsert_card(card)
