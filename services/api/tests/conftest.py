"""Run the canvas-edit tests against the in-memory store always, and against Postgres too when
``TEAMHUB_TEST_DATABASE_URL`` points at a scratch database (its public schema is wiped)."""

import os
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from teamhub_api.assistant.graph import Assistant
from teamhub_api.assistant.models import RuleEditModel
from teamhub_api.deps import set_assistant
from teamhub_api.main import postgres
from teamhub_api.store import MemoryStore, get_store
from teamhub_shared import audit

TEST_DB = os.environ.get("TEAMHUB_TEST_DATABASE_URL")
MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations"
BACKENDS = ["memory"] + (["postgres"] if TEST_DB else [])


async def _wipe(url: str) -> None:
    from psycopg import AsyncConnection

    async with await AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute("DROP SCHEMA public CASCADE")
        await conn.execute("CREATE SCHEMA public")


@pytest.fixture(params=BACKENDS)
async def backend(request):
    """Yields the active store; the API's get_store() returns it for the test's duration."""
    if request.param == "memory":
        store = get_store()
        assert isinstance(store, MemoryStore)
        store.clear()
        set_assistant(Assistant(RuleEditModel(), InMemorySaver()))
        yield store
        set_assistant(None)
        return
    await _wipe(TEST_DB)
    async with postgres(TEST_DB, True, str(MIGRATIONS)) as store:
        yield store


async def audit_actions(store) -> list[str]:
    sink = audit.get_sink()
    if hasattr(sink, "entries"):
        return [e.action for e in sink.entries]
    await sink.drain()
    async with store.pool.connection() as conn:
        rows = await (await conn.execute("SELECT action FROM audit_log ORDER BY id")).fetchall()
    return [r["action"] for r in rows]
