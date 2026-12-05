"""The worker's outbox: what a run produced, kept until it has been delivered.

A run's results (its card, the review it drafted or withdrew, the hub events its rules emitted)
are written here in one go once the run's output has passed the spec checks, and only then
delivered. A worker that dies after the run but before delivery loses nothing: the next run of
the same thread, a redelivered event or the sweep in ``worker --listen`` delivers what is left, in
the order it was recorded. Each effect is delivered until it lands, so delivery must be harmless
to repeat (a card upsert, a review PUT or DELETE, and an event the wake ledger dedupes all are).

- :class:`MemoryEffectLog`: one process (local runs, tests).
- :class:`PostgresEffectLog`: the ``agent_outbox`` table (migrations/0006).
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

Kind = Literal["card", "review_request", "review_withdraw", "event"]
MAX_ATTEMPTS = 10  # then the effect is left undelivered, audited, and skipped


@dataclass
class Effect:
    kind: Kind
    team: str
    thread_id: str
    payload: dict[str, Any]
    # Set by the log when recorded.
    event_key: str = ""
    agent: str = ""
    seq: int = 0
    id: int = 0
    attempts: int = 0
    recorded_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class EffectLog(Protocol):
    def record(self, event_key: str, agent: str, effects: list[Effect]) -> bool:
        """Keep a wake's effects. False (and nothing kept) if that wake already recorded some:
        the first recorded result of a wake is the one delivered."""
        ...

    def pending(
        self,
        *,
        event_key: str | None = None,
        agent: str | None = None,
        thread: tuple[str, str, str] | None = None,
        older_than: timedelta | None = None,
    ) -> list[Effect]:
        """Undelivered effects in the order recorded. ``thread`` is (team, agent, thread_id)."""
        ...

    def delivered(self, effect: Effect) -> None: ...

    def failed(self, effect: Effect, error: str) -> int:
        """Count a failed delivery; returns the attempts so far."""
        ...


class MemoryEffectLog:
    def __init__(self) -> None:
        self.rows: list[Effect] = []
        self.done: set[int] = set()
        self._next = 1

    def record(self, event_key: str, agent: str, effects: list[Effect]) -> bool:
        if any(r.event_key == event_key and r.agent == agent for r in self.rows):
            return False
        for seq, effect in enumerate(effects):
            effect.event_key, effect.agent, effect.seq = event_key, agent, seq
            effect.id = self._next
            effect.recorded_at = datetime.now(UTC)
            self._next += 1
            self.rows.append(effect)
        return True

    def pending(self, *, event_key=None, agent=None, thread=None, older_than=None) -> list[Effect]:
        cutoff = datetime.now(UTC) - older_than if older_than else None
        return [
            r
            for r in self.rows
            if r.id not in self.done
            and r.attempts < MAX_ATTEMPTS
            and (event_key is None or r.event_key == event_key)
            and (agent is None or r.agent == agent)
            and (thread is None or (r.team, r.agent, r.thread_id) == thread)
            and (cutoff is None or r.recorded_at <= cutoff)
        ]

    def delivered(self, effect: Effect) -> None:
        self.done.add(effect.id)

    def failed(self, effect: Effect, error: str) -> int:
        effect.attempts += 1
        return effect.attempts


class PostgresEffectLog:
    """Needs psycopg (``teamhub-agents[aws]``)."""

    def __init__(self, conninfo: str) -> None:
        import psycopg  # noqa: PLC0415 - optional dependency

        self.conn = psycopg.connect(conninfo, autocommit=True)

    def record(self, event_key: str, agent: str, effects: list[Effect]) -> bool:
        with self.conn.transaction():
            # Serialise two workers recording the same wake (a stale takeover racing the original).
            self.conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{event_key}|{agent}",)
            )
            seen = self.conn.execute(
                "SELECT 1 FROM agent_outbox WHERE event_key = %s AND agent = %s LIMIT 1",
                (event_key, agent),
            ).fetchone()
            if seen:
                return False
            for seq, e in enumerate(effects):
                self.conn.execute(
                    "INSERT INTO agent_outbox "
                    "(event_key, agent, seq, team, thread_id, kind, payload) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)",
                    (event_key, agent, seq, e.team, e.thread_id, e.kind, json.dumps(e.payload)),
                )
        return True

    PENDING = (
        "SELECT id, event_key, agent, seq, team, thread_id, kind, payload, attempts, recorded_at "
        "FROM agent_outbox WHERE delivered_at IS NULL AND attempts < %(max)s "
        "AND (%(key)s::text IS NULL OR event_key = %(key)s) "
        "AND (%(agent)s::text IS NULL OR agent = %(agent)s) "
        "AND (%(team)s::text IS NULL "
        "OR (team, agent, thread_id) = (%(team)s, %(t_agent)s, %(t_id)s)) "
        "AND (%(age)s::interval IS NULL OR recorded_at <= now() - %(age)s::interval) "
        "ORDER BY id"
    )

    def pending(self, *, event_key=None, agent=None, thread=None, older_than=None) -> list[Effect]:
        team, t_agent, t_id = thread or (None, None, None)
        args = {
            "max": MAX_ATTEMPTS,
            "key": event_key,
            "agent": agent,
            "team": team,
            "t_agent": t_agent,
            "t_id": t_id,
            "age": older_than,
        }
        rows = self.conn.execute(self.PENDING, args).fetchall()
        return [
            Effect(
                kind=r[6],
                team=r[4],
                thread_id=r[5],
                payload=r[7] if isinstance(r[7], dict) else json.loads(r[7]),
                event_key=r[1],
                agent=r[2],
                seq=r[3],
                id=r[0],
                attempts=r[8],
                recorded_at=r[9],
            )
            for r in rows
        ]

    def delivered(self, effect: Effect) -> None:
        self.conn.execute(
            "UPDATE agent_outbox SET delivered_at = now() WHERE id = %s", (effect.id,)
        )

    def failed(self, effect: Effect, error: str) -> int:
        row = self.conn.execute(
            "UPDATE agent_outbox SET attempts = attempts + 1, last_error = %s WHERE id = %s "
            "RETURNING attempts",
            (error[:500], effect.id),
        ).fetchone()
        return row[0] if row else MAX_ATTEMPTS
