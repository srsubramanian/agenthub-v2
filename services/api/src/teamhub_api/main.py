from contextlib import asynccontextmanager

from fastapi import FastAPI
from teamhub_shared.config import get_settings
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.demo import DEMO_TEAM, DEMO_TEAM_NAME, demo_cards
from teamhub_shared.models import OnCallSlot

from teamhub_api import ws
from teamhub_api.mcp_server import mcp
from teamhub_api.routes import cards, parts, reviews, teams
from teamhub_api.store import MemoryStore, get_store


def seed_demo(store: MemoryStore) -> None:
    """Local only: made-up cards and on-call for one team, so the canvas has something to show."""
    if store.cards:
        return
    store.team_names[DEMO_TEAM] = DEMO_TEAM_NAME
    for card in demo_cards(DEMO_TEAM):
        store.cards[card.id] = card
    store.on_call[DEMO_TEAM] = [
        OnCallSlot(role=s.role, person=s.person, handle=s.handle, until=s.until)
        for s in demo_systems(DEMO_TEAM).on_call(DEMO_TEAM)
    ]


def create_app(*, seed: bool | None = None) -> FastAPI:
    settings = get_settings()
    if seed is None:
        seed = settings.env == "local" and settings.demo_data
    mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if seed:
            seed_demo(get_store())
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Team Hub API", version="0.1.0", lifespan=lifespan)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(cards.router)
    app.include_router(teams.router)
    app.include_router(parts.router)
    app.include_router(reviews.router)
    app.include_router(ws.router)
    app.mount("/mcp", mcp_app)
    return app


app = create_app()
