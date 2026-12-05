"""In-memory store for local/dev and tests. A Postgres store will implement the same methods."""

import asyncio
from datetime import UTC, datetime

from fastapi import WebSocket
from teamhub_shared.models import Card, LiveEvent, OnCallSlot
from teamhub_shared.queries import FakeQueryResolver, QueryResolver


class MemoryStore:
    def __init__(self, resolver: QueryResolver | None = None) -> None:
        self.cards: dict[str, Card] = {}
        self.on_call: dict[str, list[OnCallSlot]] = {}
        self.team_names: dict[str, str] = {}
        self.listeners: set[WebSocket] = set()
        # Production: a resolver over a read-only cache the agent workers fill. The API itself holds
        # no credentials for systems of record.
        self.resolver: QueryResolver = resolver or FakeQueryResolver()
        self._lock = asyncio.Lock()

    def list_cards(self, team: str | None = None, *, include_expired: bool = False) -> list[Card]:
        now = datetime.now(UTC)
        cards = [
            c
            for c in self.cards.values()
            if (team is None or c.team == team) and (include_expired or not c.is_expired(now))
        ]
        return sorted(cards, key=lambda c: (not c.pinned, -c.urgency, c.created_at))

    def get_card(self, card_id: str) -> Card | None:
        return self.cards.get(card_id)

    async def upsert_card(self, card: Card) -> Card:
        async with self._lock:
            self.cards[card.id] = card
        await self.broadcast(LiveEvent(type="card.upserted", payload=card.model_dump(mode="json")))
        return card

    async def set_on_call(self, team: str, slots: list[OnCallSlot]) -> list[OnCallSlot]:
        async with self._lock:
            self.on_call[team] = slots
        await self.broadcast(
            LiveEvent(
                type="oncall.updated",
                payload={"team": team, "slots": [s.model_dump(mode="json") for s in slots]},
            )
        )
        return slots

    def clear(self) -> None:
        self.cards.clear()
        self.on_call.clear()
        self.team_names.clear()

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
