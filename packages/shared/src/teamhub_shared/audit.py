"""Append-only audit log helper. Every agent read, conclusion and proposal goes through record()."""

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field

from teamhub_shared.parts import redact_secrets

log = logging.getLogger(__name__)

REDACT_KEYS = frozenset({"pan", "card_number", "cvv", "password", "token", "secret", "api_key"})


class AuditEntry(BaseModel):
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    actor: str
    action: str
    thread_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class AuditSink(Protocol):
    def write(self, entry: AuditEntry) -> None: ...


class MemoryAuditSink:
    """Local/test sink. Production uses a Postgres sink writing to the audit_log table."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class SyncPostgresAuditSink:
    """For the agent worker (a short, synchronous process): one connection, one insert per entry.

    Needs psycopg (``teamhub-agents[aws]``). The API uses its own async sink.
    """

    def __init__(self, conninfo: str) -> None:
        import psycopg  # noqa: PLC0415 - optional dependency
        from psycopg.types.json import Jsonb  # noqa: PLC0415

        self._jsonb = Jsonb
        self.conn = psycopg.connect(conninfo, autocommit=True)

    def write(self, entry: AuditEntry) -> None:
        self.conn.execute(
            "INSERT INTO audit_log (at, actor, action, thread_id, detail) "
            "VALUES (%s, %s, %s, %s, %s)",
            (
                entry.at,
                entry.actor,
                entry.action,
                entry.thread_id,
                self._jsonb(entry.model_dump(mode="json")["detail"]),
            ),
        )


_sink: AuditSink = MemoryAuditSink()


def set_sink(sink: AuditSink) -> None:
    global _sink
    _sink = sink


def get_sink() -> AuditSink:
    return _sink


def _redact_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return redact(value)
    if isinstance(value, list):
        return [_redact_value(v) for v in value]
    if isinstance(value, str):
        return redact_secrets(value)
    return value


def redact(detail: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in detail.items():
        if key.lower() in REDACT_KEYS:
            out[key] = "[redacted]"
        else:
            out[key] = _redact_value(value)
    return out


_bound: ContextVar[Mapping[str, Any] | None] = ContextVar("audit_bound", default=None)


@contextmanager
def bind(**fields: Any) -> Iterator[None]:
    """Stamp every record written inside the block with these fields (they never overwrite a
    record's own). The dispatcher binds ``agent_version`` and ``cause`` (the key of the outside
    event that started the chain), so one story can be traced across agents."""
    token = _bound.set(
        {**(_bound.get() or {}), **{k: v for k, v in fields.items() if v is not None}}
    )
    try:
        yield
    finally:
        _bound.reset(token)


def record(
    actor: str, action: str, thread_id: str | None = None, detail: Mapping[str, Any] | None = None
) -> AuditEntry:
    entry = AuditEntry(
        actor=actor,
        action=action,
        thread_id=thread_id,
        detail=redact({**(_bound.get() or {}), **(detail or {})}),
    )
    _sink.write(entry)
    log.info("audit %s %s thread=%s", actor, action, thread_id)
    return entry
