"""Append-only audit log helper. Every agent read, conclusion and proposal goes through record()."""

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field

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


_sink: AuditSink = MemoryAuditSink()


def set_sink(sink: AuditSink) -> None:
    global _sink
    _sink = sink


def get_sink() -> AuditSink:
    return _sink


def redact(detail: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in detail.items():
        if key.lower() in REDACT_KEYS:
            out[key] = "[redacted]"
        elif isinstance(value, Mapping):
            out[key] = redact(value)
        else:
            out[key] = value
    return out


def record(
    actor: str, action: str, thread_id: str | None = None, detail: Mapping[str, Any] | None = None
) -> AuditEntry:
    entry = AuditEntry(actor=actor, action=action, thread_id=thread_id, detail=redact(detail or {}))
    _sink.write(entry)
    log.info("audit %s %s thread=%s", actor, action, thread_id)
    return entry
