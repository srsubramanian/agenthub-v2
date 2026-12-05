"""PostgreSQL store (Aurora PostgreSQL compatible). Used when ``TEAMHUB_DATABASE_URL`` is set.

Cards, card versions, canvas events, edits, notes, inbox items and the audit log live here. The
LangGraph checkpointer shares the same pool; its tables come from its own ``setup()``.
"""

import asyncio
import json
import logging

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from teamhub_shared.audit import AuditEntry
from teamhub_shared.events import HubEvent
from teamhub_shared.models import (
    CanvasEdit,
    CanvasEvent,
    Card,
    CardNote,
    CardVersion,
    EditStatus,
    InboxItem,
    OnCallSlot,
    ValidationRun,
    Workstream,
)
from teamhub_shared.queries import QueryResolver

from teamhub_api.store import Store, sort_cards

log = logging.getLogger(__name__)


def _doc(model) -> Jsonb:
    return Jsonb(model.model_dump(mode="json"))


class PostgresStore(Store):
    def __init__(self, conninfo: str, resolver: QueryResolver | None = None) -> None:
        super().__init__(resolver)
        # autocommit + dict rows is what the LangGraph Postgres checkpointer expects; store writes
        # that touch two tables open an explicit transaction.
        self.pool = AsyncConnectionPool(
            conninfo,
            open=False,
            min_size=1,
            max_size=10,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )

    async def open(self) -> None:
        await self.pool.open(wait=True)

    async def close(self) -> None:
        await self.pool.close()

    # --- cards ------------------------------------------------------------------------------------

    async def list_cards(
        self,
        team: str | None = None,
        *,
        include_expired: bool = False,
        include_hidden: bool = False,
    ) -> list[Card]:
        sql = "SELECT doc FROM cards WHERE doc <> '{}'::jsonb"
        args: list = []
        if team is not None:
            sql += " AND team = %s"
            args.append(team)
        if not include_hidden:
            sql += " AND NOT hidden"
        if not include_expired:
            sql += " AND (expires_at IS NULL OR expires_at > now())"
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(sql, args)).fetchall()
        return sort_cards([Card.model_validate(r["doc"]) for r in rows])

    async def get_card(self, card_id: str) -> Card | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute("SELECT doc FROM cards WHERE id = %s", (card_id,))
            ).fetchone()
        return Card.model_validate(row["doc"]) if row and row["doc"] else None

    async def _write_card(self, card: Card, version: CardVersion) -> Card:
        async with self.pool.connection() as conn, conn.transaction():
            row = await (
                await conn.execute("SELECT version FROM cards WHERE id = %s FOR UPDATE", (card.id,))
            ).fetchone()
            number = (row["version"] + 1) if row else 1
            card = card.model_copy(update={"version": number})
            doc = _doc(card)
            await conn.execute(
                """
                INSERT INTO cards (id, team, agent, thread_id, title, why, urgency, kind, body,
                                   sources, pinned, created_at, expires_at, doc, version, hidden,
                                   updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (id) DO UPDATE SET
                    team = EXCLUDED.team, agent = EXCLUDED.agent, thread_id = EXCLUDED.thread_id,
                    title = EXCLUDED.title, why = EXCLUDED.why, urgency = EXCLUDED.urgency,
                    kind = EXCLUDED.kind, body = EXCLUDED.body, sources = EXCLUDED.sources,
                    pinned = EXCLUDED.pinned, expires_at = EXCLUDED.expires_at,
                    doc = EXCLUDED.doc, version = EXCLUDED.version, hidden = EXCLUDED.hidden,
                    updated_at = now()
                """,
                (
                    card.id,
                    card.team,
                    card.agent.value,
                    card.thread_id,
                    card.title,
                    card.why,
                    card.urgency,
                    card.kind.value,
                    Jsonb(card.body),
                    Jsonb([s.model_dump(mode="json") for s in card.sources]),
                    card.pinned,
                    card.created_at,
                    card.expires_at,
                    doc,
                    number,
                    card.hidden,
                ),
            )
            await conn.execute(
                """
                INSERT INTO card_versions (card_id, version, team, doc, author, change, request,
                                           edit_id, at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    card.id,
                    number,
                    card.team,
                    doc,
                    version.author,
                    version.change,
                    version.request,
                    version.edit_id,
                    version.at,
                ),
            )
        return card

    async def card_versions(self, card_id: str) -> list[CardVersion]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT * FROM card_versions WHERE card_id = %s ORDER BY version", (card_id,)
                )
            ).fetchall()
        return [
            CardVersion(
                card_id=r["card_id"],
                version=r["version"],
                card=Card.model_validate(r["doc"]),
                author=r["author"],
                change=r["change"],
                request=r["request"],
                edit_id=r["edit_id"],
                at=r["at"],
            )
            for r in rows
        ]

    # --- team -------------------------------------------------------------------------------------

    async def team_name(self, team: str) -> str:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute("SELECT name FROM teams WHERE id = %s", (team,))
            ).fetchone()
        return row["name"] if row else team

    async def set_team_name(self, team: str, name: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO teams (id, name) VALUES (%s, %s) "
                "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, updated_at = now()",
                (team, name),
            )

    async def get_on_call(self, team: str) -> list[OnCallSlot]:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute("SELECT on_call FROM teams WHERE id = %s", (team,))
            ).fetchone()
        return [OnCallSlot.model_validate(s) for s in row["on_call"]] if row else []

    async def _write_on_call(self, team: str, slots: list[OnCallSlot]) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO teams (id, name, on_call) VALUES (%s, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET on_call = EXCLUDED.on_call, updated_at = now()",
                (team, team, Jsonb([s.model_dump(mode="json") for s in slots])),
            )

    # --- workstreams ------------------------------------------------------------------------------

    async def list_workstreams(self, team: str) -> list[Workstream]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT doc FROM workstreams WHERE team = %s ORDER BY position, id", (team,)
                )
            ).fetchall()
        return [Workstream.model_validate(r["doc"]) for r in rows]

    async def _write_workstream(self, ws: Workstream, position: int | None = None) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO workstreams (team, id, area, position, owner, doc) "
                "VALUES (%s, %s, %s, COALESCE(%s, 0), %s, %s) "
                "ON CONFLICT (team, id) DO UPDATE SET area = EXCLUDED.area, "
                "position = COALESCE(%s, workstreams.position), owner = EXCLUDED.owner, "
                "doc = EXCLUDED.doc, updated_at = now()",
                (ws.team, ws.id, ws.area.value, position, ws.owner, _doc(ws), position),
            )

    # --- edits ------------------------------------------------------------------------------------

    async def _write_edit(self, edit: CanvasEdit) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO canvas_edits (id, team, author, status, visibility, doc, created_at,
                                          updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status,
                    visibility = EXCLUDED.visibility, doc = EXCLUDED.doc,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    edit.id,
                    edit.team,
                    edit.author,
                    edit.status.value,
                    edit.visibility.value,
                    _doc(edit),
                    edit.created_at,
                    edit.updated_at,
                ),
            )

    async def get_edit(self, edit_id: str) -> CanvasEdit | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute("SELECT doc FROM canvas_edits WHERE id = %s", (edit_id,))
            ).fetchone()
        return CanvasEdit.model_validate(row["doc"]) if row else None

    async def list_edits(
        self, team: str, *, author: str | None = None, statuses: set[EditStatus] | None = None
    ) -> list[CanvasEdit]:
        sql = "SELECT doc FROM canvas_edits WHERE team = %s"
        args: list = [team]
        if author is not None:
            sql += " AND author = %s"
            args.append(author)
        if statuses is not None:
            sql += " AND status = ANY(%s)"
            args.append([s.value for s in statuses])
        sql += " ORDER BY created_at"
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(sql, args)).fetchall()
        return [CanvasEdit.model_validate(r["doc"]) for r in rows]

    # --- notes ------------------------------------------------------------------------------------

    async def _write_note(self, note: CardNote) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO card_notes (id, team, card_id, author, text, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (note.id, note.team, note.card_id, note.author, note.text, note.created_at),
            )

    async def list_notes(self, team: str, limit: int = 50) -> list[CardNote]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT id, team, card_id, author, text, created_at FROM card_notes "
                    "WHERE team = %s ORDER BY created_at DESC LIMIT %s",
                    (team, limit),
                )
            ).fetchall()
        return [CardNote.model_validate(r) for r in rows]

    # --- prod validation --------------------------------------------------------------------------

    async def add_validation_run(self, run: ValidationRun) -> ValidationRun:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO validation_runs "
                "(id, team, suite, thread_id, status, started_at, received_at, doc) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    run.id,
                    run.result.team,
                    run.result.suite,
                    run.thread_id,
                    run.status.value,
                    run.result.started_at,
                    run.received_at,
                    _doc(run),
                ),
            )
        return run

    async def list_validation_runs(
        self, team: str, suite: str | None = None, limit: int = 50
    ) -> list[ValidationRun]:
        sql = "SELECT doc FROM validation_runs WHERE team = %s"
        args: list = [team]
        if suite is not None:
            sql += " AND suite = %s"
            args.append(suite)
        sql += " ORDER BY received_at DESC LIMIT %s"
        args.append(limit)
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(sql, args)).fetchall()
        return [ValidationRun.model_validate(r["doc"]) for r in rows]

    # --- hub events -------------------------------------------------------------------------------

    async def add_hub_event(self, event: HubEvent, *, delivered: bool) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO hub_events "
                "(key, type, source, team, ref, occurred_at, received_at, delivered_at, doc) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, CASE WHEN %s THEN now() END, %s) "
                "ON CONFLICT (key) DO NOTHING",
                (
                    event.key,
                    event.type.value,
                    event.source,
                    event.team,
                    event.ref,
                    event.occurred_at,
                    event.received_at,
                    delivered,
                    _doc(event),
                ),
            )
            return cur.rowcount == 1

    async def forget_hub_event(self, key: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "DELETE FROM hub_events WHERE key = %s AND delivered_at IS NOT NULL "
                "AND received_at > now() - interval '5 minutes'",
                (key,),
            )

    async def claim_hub_events(self, limit: int = 20) -> list[HubEvent]:
        # SKIP LOCKED: two local workers never get the same event.
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "UPDATE hub_events SET delivered_at = now() WHERE key IN ("
                    "  SELECT key FROM hub_events WHERE delivered_at IS NULL"
                    "  ORDER BY seq LIMIT %s FOR UPDATE SKIP LOCKED"
                    ") RETURNING seq, doc",
                    (limit,),
                )
            ).fetchall()
        return [HubEvent.model_validate(r["doc"]) for r in sorted(rows, key=lambda r: r["seq"])]

    async def list_hub_events(self, team: str, limit: int = 50) -> list[HubEvent]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT doc FROM hub_events WHERE team = %s ORDER BY seq DESC LIMIT %s",
                    (team, limit),
                )
            ).fetchall()
        return [HubEvent.model_validate(r["doc"]) for r in rows]

    async def find_agent_card(self, team: str, agent: str, thread_id: str) -> Card | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT doc FROM cards WHERE team = %s AND agent = %s "
                    "AND thread_id = %s AND doc <> '{}'::jsonb ORDER BY created_at LIMIT 1",
                    (team, agent, thread_id),
                )
            ).fetchone()
        return Card.model_validate(row["doc"]) if row else None

    # --- inbox ------------------------------------------------------------------------------------

    async def add_inbox(self, item: InboxItem) -> InboxItem:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO inbox_items (id, person, agent, thread_id, kind, title, payload,
                                         approver, status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    item.id,
                    item.person,
                    item.agent.value,
                    item.thread_id,
                    item.kind.value,
                    item.title,
                    Jsonb(item.payload),
                    item.approver,
                    item.status,
                    item.created_at,
                ),
            )
        return item

    async def set_inbox_status(self, item_id: str, status: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE inbox_items SET status = %s WHERE id = %s", (status, item_id)
            )

    async def open_review(self, thread_id: str) -> InboxItem | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM inbox_items WHERE thread_id = %s AND kind = 'review' "
                    "AND status = 'open' ORDER BY created_at DESC LIMIT 1",
                    (thread_id,),
                )
            ).fetchone()
        return InboxItem.model_validate(row) if row else None

    async def list_inbox(self, person: str) -> list[InboxItem]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT * FROM inbox_items WHERE person = %s ORDER BY created_at DESC",
                    (person,),
                )
            ).fetchall()
        return [InboxItem.model_validate(r) for r in rows]

    # --- history ----------------------------------------------------------------------------------

    async def _append_event(self, event: CanvasEvent) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO canvas_events (team, type, actor, subject_id, payload, at) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    event.team,
                    event.type,
                    event.actor,
                    event.subject_id,
                    Jsonb(event.payload),
                    event.at,
                ),
            )

    async def events(self, team: str, limit: int = 200) -> list[CanvasEvent]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT * FROM canvas_events WHERE team = %s ORDER BY id DESC LIMIT %s",
                    (team, limit),
                )
            ).fetchall()
        return [CanvasEvent.model_validate(r) for r in rows]


class PostgresAuditSink:
    """Writes audit entries to the append-only ``audit_log`` table without blocking handlers.

    ``audit.record`` is synchronous, so each write is scheduled on the app's event loop (from any
    thread) and awaited on ``drain()``, which runs at shutdown.
    """

    def __init__(self, pool: AsyncConnectionPool, loop: asyncio.AbstractEventLoop) -> None:
        self.pool = pool
        self.loop = loop
        self._pending: set[asyncio.Task] = set()

    def write(self, entry: AuditEntry) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            self._schedule(entry)
        else:  # e.g. a sync LangGraph node running in a worker thread
            self.loop.call_soon_threadsafe(self._schedule, entry)

    def _schedule(self, entry: AuditEntry) -> None:
        task = self.loop.create_task(self._insert(entry))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _insert(self, entry: AuditEntry) -> None:
        try:
            async with self.pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO audit_log (at, actor, action, thread_id, detail) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        entry.at,
                        entry.actor,
                        entry.action,
                        entry.thread_id,
                        Jsonb(json.loads(json.dumps(entry.detail, default=str))),
                    ),
                )
        except Exception:
            log.exception("audit write failed for %s", entry.action)

    async def drain(self) -> None:
        if self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)
