import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from teamhub_shared import audit
from teamhub_shared.config import get_settings
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.demo import DEMO_TEAM, DEMO_TEAM_NAME, demo_cards, demo_workstreams
from teamhub_shared.models import OnCallSlot

from teamhub_api import ws
from teamhub_api.deps import set_assistant
from teamhub_api.mcp_server import mcp
from teamhub_api.routes import (
    cards,
    edits,
    events,
    inbox,
    parts,
    reviews,
    runner,
    teams,
    validation,
)
from teamhub_api.store import Store, get_store, set_store

log = logging.getLogger(__name__)


async def seed_demo(store: Store) -> None:
    """Local only: made-up cards and on-call for one team, so the canvas has something to show."""
    if await store.list_cards(DEMO_TEAM, include_expired=True, include_hidden=True):
        return
    await store.set_team_name(DEMO_TEAM, DEMO_TEAM_NAME)
    await store.define_workstreams(DEMO_TEAM, demo_workstreams(DEMO_TEAM), actor="demo.seed")
    for card in demo_cards(DEMO_TEAM):
        await store.save_card(card, author=str(card.agent), change="demo.seed")
    await store.set_on_call(
        DEMO_TEAM,
        [
            OnCallSlot(role=s.role, person=s.person, handle=s.handle, until=s.until)
            for s in demo_systems(DEMO_TEAM).on_call(DEMO_TEAM)
        ],
        actor="demo.seed",
    )


@asynccontextmanager
async def postgres(database_url: str, auto_migrate: bool, migrations_dir: str):
    """Swap in the Postgres store, audit sink and LangGraph checkpointer for the app's lifetime."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver  # noqa: PLC0415

    from teamhub_api.assistant.graph import Assistant  # noqa: PLC0415
    from teamhub_api.assistant.models import choose_model  # noqa: PLC0415
    from teamhub_api.migrate import migrate  # noqa: PLC0415
    from teamhub_api.pg_store import PostgresAuditSink, PostgresStore  # noqa: PLC0415

    store = PostgresStore(database_url)
    await store.open()
    previous_store, previous_sink = get_store(), audit.get_sink()
    sink = PostgresAuditSink(store.pool, asyncio.get_running_loop())
    try:
        if auto_migrate:
            async with store.pool.connection() as conn:
                await migrate(conn, Path(migrations_dir))
        saver = AsyncPostgresSaver(store.pool)  # type: ignore[arg-type]
        await saver.setup()
        set_store(store)
        audit.set_sink(sink)
        set_assistant(Assistant(choose_model(get_settings()), saver))
        yield store
    finally:
        await sink.drain()
        set_store(previous_store)
        audit.set_sink(previous_sink)
        set_assistant(None)
        await store.close()


def create_app(*, seed: bool | None = None) -> FastAPI:
    settings = get_settings()
    if seed is None:
        seed = settings.env == "local" and settings.demo_data
    mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            if settings.database_url:
                async with postgres(
                    settings.database_url, settings.auto_migrate, settings.migrations_dir
                ) as store:
                    log.info("using Postgres store")
                    if seed:
                        await seed_demo(store)
                    yield
            else:
                log.info("TEAMHUB_DATABASE_URL unset: using the in-memory store")
                if seed:
                    await seed_demo(get_store())
                yield

    app = FastAPI(title="Team Hub API", version="0.2.0", lifespan=lifespan)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(cards.router)
    app.include_router(teams.router)
    app.include_router(edits.router)
    app.include_router(events.router)
    app.include_router(inbox.router)
    app.include_router(parts.router)
    app.include_router(reviews.router)
    app.include_router(validation.router)
    app.include_router(runner.router)
    app.include_router(ws.router)
    app.mount("/mcp", mcp_app)
    return app


app = create_app()
