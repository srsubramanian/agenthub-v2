from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from teamhub_api.deps import StoreDep

router = APIRouter()


@router.websocket("/v1/live")
async def live(ws: WebSocket, store: StoreDep) -> None:
    """Stream LiveEvent envelopes (card.upserted, edit.shared, note.created, ...) to the canvas.

    Each API instance streams its own writes. With more than one instance, fan out through
    Postgres LISTEN/NOTIFY on canvas_events (not wired yet).
    """
    await ws.accept()
    store.listeners.add(ws)
    try:
        while True:
            await ws.receive_text()  # keepalive / client pings
    except WebSocketDisconnect:
        store.listeners.discard(ws)
