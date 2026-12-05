"""Storage for the canvas. Two implementations behind one async interface:

- ``MemoryStore``: local/dev and tests, used when ``TEAMHUB_DATABASE_URL`` is unset.
- ``PostgresStore`` (``pg_store.py``): Aurora-compatible PostgreSQL.

History is append-only: every change to a card writes a new ``CardVersion`` and every change a team
can see writes a ``CanvasEvent``. The latest card is kept separately for fast reads only.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from datetime import UTC, datetime

from fastapi import WebSocket
from teamhub_shared.events import HubEvent
from teamhub_shared.models import (
    CanvasEdit,
    CanvasEvent,
    Card,
    CardNote,
    CardVersion,
    EditStatus,
    InboxItem,
    LiveEvent,
    OnCallSlot,
    ValidationRun,
    Workstream,
)
from teamhub_shared.queries import FakeQueryResolver, QueryResolver

log = logging.getLogger(__name__)


def sort_cards(cards: list[Card]) -> list[Card]:
    return sorted(cards, key=lambda c: (not c.pinned, -c.urgency, c.created_at))


class Store(ABC):
    """What the API needs from storage. Methods that change state also log a CanvasEvent."""

    def __init__(self, resolver: QueryResolver | None = None) -> None:
        self.listeners: set[WebSocket] = set()
        # Production: a resolver over a read-only cache the agent workers fill. The API itself holds
        # no credentials for systems of record.
        self.resolver: QueryResolver = resolver or FakeQueryResolver()
        # Set when a new hub event is stored, so a local worker's long poll returns at once.
        self.new_events = asyncio.Event()

    # --- cards ------------------------------------------------------------------------------------

    @abstractmethod
    async def list_cards(
        self,
        team: str | None = None,
        *,
        include_expired: bool = False,
        include_hidden: bool = False,
    ) -> list[Card]: ...

    @abstractmethod
    async def get_card(self, card_id: str) -> Card | None: ...

    @abstractmethod
    async def _write_card(self, card: Card, version: CardVersion) -> Card:
        """Store ``card`` as the latest and append ``version``. Assigns the version number."""

    async def save_card(
        self,
        card: Card,
        *,
        author: str,
        change: str,
        request: str | None = None,
        edit_id: str | None = None,
    ) -> Card:
        """Write a new version of a card (agent post, shared edit, undo, pin) and tell the team."""
        card = card.model_copy(update={"private_edit_id": None})
        version = CardVersion(
            card_id=card.id,
            version=0,  # assigned inside _write_card, under a lock
            card=card,
            author=author,
            change=change,
            request=request,
            edit_id=edit_id,
        )
        saved = await self._write_card(card, version)
        await self.emit(
            CanvasEvent(
                team=saved.team,
                type="card.upserted",
                actor=author,
                subject_id=saved.id,
                payload={"version": saved.version, "change": change, "edit_id": edit_id},
            ),
            live_payload=saved.model_dump(mode="json"),
        )
        return saved

    async def upsert_card(self, card: Card) -> Card:
        """An agent posts or refreshes a card.

        One card per agent per thread: a card for a thread that already has one from the same agent
        becomes a new version of that card (same id, pin and hidden state kept), so an event that
        wakes an agent updates its card in place instead of adding another.
        """
        existing = await self.find_agent_card(card.team, card.agent, card.thread_id)
        if existing is not None and existing.id != card.id:
            card = card.model_copy(
                update={"id": existing.id, "pinned": existing.pinned, "hidden": existing.hidden}
            )
        return await self.save_card(card, author=str(card.agent), change="agent.upsert")

    async def find_agent_card(self, team: str, agent: str, thread_id: str) -> Card | None:
        cards = await self.list_cards(team, include_expired=True, include_hidden=True)
        return next((c for c in cards if c.agent == agent and c.thread_id == thread_id), None)

    @abstractmethod
    async def card_versions(self, card_id: str) -> list[CardVersion]: ...

    # --- team -------------------------------------------------------------------------------------

    @abstractmethod
    async def team_name(self, team: str) -> str: ...

    @abstractmethod
    async def set_team_name(self, team: str, name: str) -> None: ...

    @abstractmethod
    async def get_on_call(self, team: str) -> list[OnCallSlot]: ...

    @abstractmethod
    async def _write_on_call(self, team: str, slots: list[OnCallSlot]) -> None: ...

    async def set_on_call(
        self, team: str, slots: list[OnCallSlot], actor: str = "briefing"
    ) -> list[OnCallSlot]:
        await self._write_on_call(team, slots)
        payload = {"team": team, "slots": [s.model_dump(mode="json") for s in slots]}
        await self.emit(
            CanvasEvent(team=team, type="oncall.updated", actor=actor, payload=payload),
            live_payload=payload,
        )
        return slots

    # --- workstreams (ownership) ------------------------------------------------------------------

    @abstractmethod
    async def list_workstreams(self, team: str) -> list[Workstream]:
        """In definition order: the first workstream of an area is its default."""

    @abstractmethod
    async def _write_workstream(self, ws: Workstream, position: int | None = None) -> None:
        """Insert or replace. ``position`` keeps the definition order; None keeps the current."""

    async def get_workstream(self, team: str, ws_id: str) -> Workstream | None:
        return next((w for w in await self.list_workstreams(team) if w.id == ws_id), None)

    async def define_workstreams(
        self, team: str, workstreams: list[Workstream], actor: str
    ) -> list[Workstream]:
        """Set the team's workstreams. Existing owners stay unless the definition names one."""
        current = {w.id: w for w in await self.list_workstreams(team)}
        for i, ws in enumerate(workstreams):
            old = current.get(ws.id)
            if old is not None and ws.owner is None:
                ws = ws.model_copy(update={"owner": old.owner, "claimed_at": old.claimed_at})
            await self._write_workstream(ws.model_copy(update={"team": team}), position=i)
        payload = {"team": team, "ids": [w.id for w in workstreams]}
        await self.emit(
            CanvasEvent(team=team, type="workstreams.defined", actor=actor, payload=payload),
            live_payload=payload,
        )
        return await self.list_workstreams(team)

    async def set_owner(
        self, ws: Workstream, owner: str | None, *, actor: str, change: str
    ) -> Workstream:
        """Record a new owner (claim, release, undo) and tell the team."""
        previous = ws.owner
        ws = ws.model_copy(
            update={"owner": owner, "claimed_at": datetime.now(UTC) if owner else None}
        )
        await self._write_workstream(ws)
        await self.emit(
            CanvasEvent(
                team=ws.team,
                type=f"workstream.{change}",
                actor=actor,
                subject_id=ws.id,
                payload={"owner": owner, "previous_owner": previous},
            ),
            live_payload={"workstream": ws.model_dump(mode="json"), "previous_owner": previous},
        )
        return ws

    # --- edits ------------------------------------------------------------------------------------

    @abstractmethod
    async def _write_edit(self, edit: CanvasEdit) -> None: ...

    @abstractmethod
    async def get_edit(self, edit_id: str) -> CanvasEdit | None: ...

    @abstractmethod
    async def list_edits(
        self, team: str, *, author: str | None = None, statuses: set[EditStatus] | None = None
    ) -> list[CanvasEdit]:
        """Oldest first."""

    async def save_edit(self, edit: CanvasEdit, actor: str) -> CanvasEdit:
        """Store the edit's new status. Private edits are logged but not broadcast."""
        edit = edit.model_copy(update={"updated_at": datetime.now(UTC)})
        await self._write_edit(edit)
        event = CanvasEvent(
            team=edit.team,
            type=f"edit.{edit.status.value}",
            actor=actor,
            subject_id=edit.id,
            payload={"status": edit.status.value, "visibility": edit.visibility.value},
        )
        team_sees = edit.status in {EditStatus.shared, EditStatus.undone}
        await self.emit(event, live_payload=event.payload if team_sees else None)
        return edit

    # --- notes ------------------------------------------------------------------------------------

    @abstractmethod
    async def _write_note(self, note: CardNote) -> None: ...

    @abstractmethod
    async def list_notes(self, team: str, limit: int = 50) -> list[CardNote]:
        """Newest first."""

    async def add_note(self, note: CardNote) -> CardNote:
        await self._write_note(note)
        payload = note.model_dump(mode="json")
        await self.emit(
            CanvasEvent(
                team=note.team,
                type="note.created",
                actor=note.author,
                subject_id=note.card_id,
                payload={"note_id": note.id},
            ),
            live_payload=payload,
        )
        return note

    # --- inbox (reviews) --------------------------------------------------------------------------

    @abstractmethod
    async def add_inbox(self, item: InboxItem) -> InboxItem: ...

    @abstractmethod
    async def set_inbox_status(self, item_id: str, status: str) -> None: ...

    @abstractmethod
    async def open_review(self, thread_id: str) -> InboxItem | None: ...

    @abstractmethod
    async def list_inbox(self, person: str) -> list[InboxItem]: ...

    async def notify_review(self, team: str, change: str, item: InboxItem) -> None:
        """Log a review request or withdrawal and tell live clients, so inboxes refresh."""
        payload = {"inbox_id": item.id, "thread_id": item.thread_id, "person": item.person}
        await self.emit(
            CanvasEvent(
                team=team, type=change, actor=str(item.agent), subject_id=item.id, payload=payload
            ),
            live_payload=payload,
        )

    # --- prod validation --------------------------------------------------------------------------

    @abstractmethod
    async def add_validation_run(self, run: ValidationRun) -> ValidationRun:
        """Append-only: a re-run is a new row."""

    @abstractmethod
    async def list_validation_runs(
        self, team: str, suite: str | None = None, limit: int = 50
    ) -> list[ValidationRun]:
        """Newest first (by when the hub received them)."""

    # --- hub events (event layer) -----------------------------------------------------------------

    @abstractmethod
    async def add_hub_event(self, event: HubEvent, *, delivered: bool) -> bool:
        """Store the event once per key. False when the key was already stored (a replay)."""

    @abstractmethod
    async def forget_hub_event(self, key: str) -> None:
        """Drop an event the bus refused, so the source's retry is not taken for a replay."""

    @abstractmethod
    async def claim_hub_events(self, limit: int = 20) -> list[HubEvent]:
        """Local bus: undelivered events, oldest first, marked delivered as they are returned."""

    @abstractmethod
    async def list_hub_events(self, team: str, limit: int = 50) -> list[HubEvent]:
        """Newest first."""

    # --- history ----------------------------------------------------------------------------------

    @abstractmethod
    async def _append_event(self, event: CanvasEvent) -> None: ...

    @abstractmethod
    async def events(self, team: str, limit: int = 200) -> list[CanvasEvent]:
        """Newest first."""

    async def emit(self, event: CanvasEvent, live_payload: dict | None = None) -> None:
        """Log the event (always) and push it to live canvases (when the team may see it)."""
        await self._append_event(event)
        if live_payload is not None:
            payload = {"team": event.team} | live_payload
            await self.broadcast(LiveEvent(type=event.type, payload=payload, at=event.at))

    async def broadcast_hub_event(self, event: HubEvent) -> None:
        """Log that a system event arrived and tell live canvases (``hub_event.received``)."""
        payload = {"key": event.key, "type": event.type.value, "ref": event.ref}
        await self.emit(
            CanvasEvent(
                team=event.team,
                type="hub_event.received",
                actor=event.source,
                subject_id=event.ref,
                payload=payload,
            ),
            live_payload=payload,
        )

    async def broadcast(self, event: LiveEvent) -> None:
        dead = []
        for ws in list(self.listeners):
            try:
                await ws.send_json(event.model_dump(mode="json"))
            except Exception:  # noqa: BLE001 - a closed socket must not break the others
                dead.append(ws)
        for ws in dead:
            self.listeners.discard(ws)

    async def open(self) -> None:  # noqa: B027 - optional hook
        """Connect. Nothing to do in memory."""

    async def close(self) -> None:  # noqa: B027 - optional hook
        """Disconnect. Nothing to do in memory."""


class MemoryStore(Store):
    def __init__(self, resolver: QueryResolver | None = None) -> None:
        super().__init__(resolver)
        self.cards: dict[str, Card] = {}
        self.versions: dict[str, list[CardVersion]] = {}
        self.on_call: dict[str, list[OnCallSlot]] = {}
        self.team_names: dict[str, str] = {}
        self.edits: dict[str, CanvasEdit] = {}
        self.notes: list[CardNote] = []
        self.inbox: dict[str, InboxItem] = {}
        self.event_log: list[CanvasEvent] = []
        self.validation_runs: list[ValidationRun] = []
        self.workstreams: dict[tuple[str, str], tuple[int, Workstream]] = {}
        self.hub_events: dict[str, tuple[HubEvent, bool]] = {}  # key -> (event, delivered)
        self._lock = asyncio.Lock()

    async def list_cards(
        self,
        team: str | None = None,
        *,
        include_expired: bool = False,
        include_hidden: bool = False,
    ) -> list[Card]:
        now = datetime.now(UTC)
        return sort_cards(
            [
                c
                for c in self.cards.values()
                if (team is None or c.team == team)
                and (include_expired or not c.is_expired(now))
                and (include_hidden or not c.hidden)
            ]
        )

    async def get_card(self, card_id: str) -> Card | None:
        return self.cards.get(card_id)

    async def _write_card(self, card: Card, version: CardVersion) -> Card:
        async with self._lock:
            history = self.versions.setdefault(card.id, [])
            number = (history[-1].version if history else 0) + 1
            card = card.model_copy(update={"version": number})
            history.append(version.model_copy(update={"version": number, "card": card}))
            self.cards[card.id] = card
        return card

    async def card_versions(self, card_id: str) -> list[CardVersion]:
        return list(self.versions.get(card_id, []))

    async def team_name(self, team: str) -> str:
        return self.team_names.get(team, team)

    async def set_team_name(self, team: str, name: str) -> None:
        self.team_names[team] = name

    async def get_on_call(self, team: str) -> list[OnCallSlot]:
        return list(self.on_call.get(team, []))

    async def _write_on_call(self, team: str, slots: list[OnCallSlot]) -> None:
        self.on_call[team] = slots

    async def list_workstreams(self, team: str) -> list[Workstream]:
        rows = [v for (t, _), v in self.workstreams.items() if t == team]
        return [w for _, w in sorted(rows, key=lambda r: r[0])]

    async def _write_workstream(self, ws: Workstream, position: int | None = None) -> None:
        key = (ws.team, ws.id)
        if position is None:
            position = (
                self.workstreams[key][0] if key in self.workstreams else len(self.workstreams)
            )
        self.workstreams[key] = (position, ws)

    async def _write_edit(self, edit: CanvasEdit) -> None:
        self.edits[edit.id] = edit

    async def get_edit(self, edit_id: str) -> CanvasEdit | None:
        return self.edits.get(edit_id)

    async def list_edits(
        self, team: str, *, author: str | None = None, statuses: set[EditStatus] | None = None
    ) -> list[CanvasEdit]:
        found = [
            e
            for e in self.edits.values()
            if e.team == team
            and (author is None or e.author == author)
            and (statuses is None or e.status in statuses)
        ]
        return sorted(found, key=lambda e: e.created_at)

    async def _write_note(self, note: CardNote) -> None:
        self.notes.append(note)

    async def list_notes(self, team: str, limit: int = 50) -> list[CardNote]:
        return [n for n in reversed(self.notes) if n.team == team][:limit]

    async def add_inbox(self, item: InboxItem) -> InboxItem:
        self.inbox[item.id] = item
        return item

    async def set_inbox_status(self, item_id: str, status: str) -> None:
        item = self.inbox[item_id]
        self.inbox[item_id] = item.model_copy(update={"status": status})

    async def open_review(self, thread_id: str) -> InboxItem | None:
        return next(
            (
                i
                for i in self.inbox.values()
                if i.thread_id == thread_id and i.kind == "review" and i.status == "open"
            ),
            None,
        )

    async def list_inbox(self, person: str) -> list[InboxItem]:
        items = [i for i in self.inbox.values() if i.person == person]
        return sorted(items, key=lambda i: i.created_at, reverse=True)

    async def add_validation_run(self, run: ValidationRun) -> ValidationRun:
        self.validation_runs.append(run)
        return run

    async def list_validation_runs(
        self, team: str, suite: str | None = None, limit: int = 50
    ) -> list[ValidationRun]:
        found = [
            r
            for r in reversed(self.validation_runs)
            if r.result.team == team and (suite is None or r.result.suite == suite)
        ]
        return found[:limit]

    async def add_hub_event(self, event: HubEvent, *, delivered: bool) -> bool:
        if event.key in self.hub_events:
            return False
        self.hub_events[event.key] = (event, delivered)
        return True

    async def forget_hub_event(self, key: str) -> None:
        self.hub_events.pop(key, None)

    async def claim_hub_events(self, limit: int = 20) -> list[HubEvent]:
        claimed = [e for e, delivered in self.hub_events.values() if not delivered][:limit]
        for e in claimed:
            self.hub_events[e.key] = (e, True)
        return claimed

    async def list_hub_events(self, team: str, limit: int = 50) -> list[HubEvent]:
        return [e for e, _ in reversed(self.hub_events.values()) if e.team == team][:limit]

    async def _append_event(self, event: CanvasEvent) -> None:
        self.event_log.append(event.model_copy(update={"id": len(self.event_log) + 1}))

    async def events(self, team: str, limit: int = 200) -> list[CanvasEvent]:
        return [e for e in reversed(self.event_log) if e.team == team][:limit]

    def clear(self) -> None:
        self.cards.clear()
        self.versions.clear()
        self.on_call.clear()
        self.team_names.clear()
        self.edits.clear()
        self.notes.clear()
        self.inbox.clear()
        self.event_log.clear()
        self.validation_runs.clear()
        self.workstreams.clear()
        self.hub_events.clear()


_store: Store = MemoryStore()


def get_store() -> Store:
    return _store


def set_store(store: Store) -> None:
    global _store
    _store = store
