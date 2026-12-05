"""In-memory store for local/dev and tests. A Postgres store will implement the same methods."""

import asyncio

from fastapi import WebSocket
from teamhub_shared.models import Card, LiveEvent


class MemoryStore:
    def __init__(self) -> None:
        self.cards: dict[str, Card] = {}
        self.listeners: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    def list_cards(self, team: str | None = None) -> list[Card]:
        cards = [c for c in self.cards.values() if team is None or c.team == team]
        return sorted(cards, key=lambda c: (not c.pinned, -c.urgency, c.created_at))

    def get_card(self, card_id: str) -> Card | None:
        return self.cards.get(card_id)

    async def upsert_card(self, card: Card) -> Card:
        async with self._lock:
            self.cards[card.id] = card
        await self.broadcast(LiveEvent(type="card.upserted", payload=card.model_dump(mode="json")))
        return card

    async def broadcast(self, event: LiveEvent) -> None:
        dead = []
        for ws in self.listeners:
            try:
                await ws.send_json(event.model_dump(mode="json"))
            except Exception:  # noqa: BLE001 - a closed socket must not break the others
                dead.append(ws)
        for ws in dead:
            self.listeners.discard(ws)


_store = MemoryStore()


def get_store() -> MemoryStore:
    return _store
