from contextlib import asynccontextmanager

from fastapi import FastAPI

from teamhub_api import ws
from teamhub_api.mcp_server import mcp
from teamhub_api.routes import cards, reviews


def create_app() -> FastAPI:
    mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Team Hub API", version="0.1.0", lifespan=lifespan)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(cards.router)
    app.include_router(reviews.router)
    app.include_router(ws.router)
    app.mount("/mcp", mcp_app)
    return app


app = create_app()
