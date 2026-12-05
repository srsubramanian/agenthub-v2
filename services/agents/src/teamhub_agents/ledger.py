"""Wake ledger: one row per (event, agent), so a replayed or redelivered event wakes nobody twice.

SQS and EventBridge deliver at least once, and an adapter may resend an event. The API already
drops a known event key; this ledger is the worker's own guard, and the record of every wake.
A wake that failed can be retried; one stuck in ``running`` for 15 minutes (a crashed worker) can
be taken over.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

STALE = timedelta(minutes=15)


class WakeLedger(Protocol):
    def claim(self, event_key: str, agent: str, thread_id: str) -> bool:
        """True if this worker should run the wake now."""
        ...

    def finish(self, event_key: str, agent: str, status: str, detail: str | None = None) -> None:
        """status: done | failed | skipped."""
        ...


@dataclass
class _Row:
    thread_id: str
    status: str
    detail: str | None
    at: datetime


class MemoryWakeLedger:
    """Local runs without Postgres, and tests. Lives as long as the worker process."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], _Row] = {}

    def claim(self, event_key: str, agent: str, thread_id: str) -> bool:
        now = datetime.now(UTC)
        row = self.rows.get((event_key, agent))
        if row and not (
            row.status == "failed" or (row.status == "running" and now - row.at > STALE)
        ):
            return False
        self.rows[(event_key, agent)] = _Row(thread_id, "running", None, now)
        return True

    def finish(self, event_key: str, agent: str, status: str, detail: str | None = None) -> None:
        row = self.rows[(event_key, agent)]
        self.rows[(event_key, agent)] = _Row(row.thread_id, status, detail, datetime.now(UTC))


class PostgresWakeLedger:
    """The ``agent_wakes`` table (migrations/0005). Needs psycopg (``teamhub-agents[aws]``)."""

    def __init__(self, conninfo: str) -> None:
        import psycopg  # noqa: PLC0415 - optional dependency

        self.conn = psycopg.connect(conninfo, autocommit=True)

    def claim(self, event_key: str, agent: str, thread_id: str) -> bool:
        cur = self.conn.execute(
            "INSERT INTO agent_wakes (event_key, agent, thread_id, status) "
            "VALUES (%s, %s, %s, 'running') "
            "ON CONFLICT (event_key, agent) DO UPDATE "
            "SET status = 'running', detail = NULL, updated_at = now() "
            "WHERE agent_wakes.status = 'failed' OR (agent_wakes.status = 'running' "
            "AND agent_wakes.updated_at < now() - %s)",
            (event_key, agent, thread_id, STALE),
        )
        return cur.rowcount == 1

    def finish(self, event_key: str, agent: str, status: str, detail: str | None = None) -> None:
        self.conn.execute(
            "UPDATE agent_wakes SET status = %s, detail = %s, updated_at = now() "
            "WHERE event_key = %s AND agent = %s",
            (status, (detail or "")[:500] or None, event_key, agent),
        )
