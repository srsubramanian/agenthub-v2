from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from teamhub_api.store import MemoryStore, get_store

router = APIRouter()


@router.websocket("/v1/live")
async def live(ws: WebSocket, store: MemoryStore = Depends(get_store)) -> None:  # noqa: B008
    """Stream LiveEvent envelopes (card.upserted, ...) to the canvas."""
    await ws.accept()
    store.listeners.add(ws)
    try:
        while True:
            await ws.receive_text()  # keepalive / client pings
    except WebSocketDisconnect:
        store.listeners.discard(ws)
