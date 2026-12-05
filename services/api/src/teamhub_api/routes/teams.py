from typing import Annotated

from fastapi import APIRouter, Depends
from teamhub_shared import audit
from teamhub_shared.models import CanvasSnapshot, OnCallSlot

from teamhub_api.canvas import build_snapshot
from teamhub_api.store import MemoryStore, get_store

router = APIRouter(prefix="/v1/teams", tags=["teams"])
Store = Annotated[MemoryStore, Depends(get_store)]


@router.get("/{team}/canvas", response_model=CanvasSnapshot)
async def get_canvas(team: str, store: Store) -> CanvasSnapshot:
    """The single-screen canvas: briefing strip, on-call, the ten areas and their cards."""
    return build_snapshot(store, team)


@router.put("/{team}/on-call", response_model=list[OnCallSlot])
async def set_on_call(team: str, slots: list[OnCallSlot], store: Store) -> list[OnCallSlot]:
    """Internal: the Briefing agent posts who is on call. Production workers write to Aurora."""
    audit.record("briefing", "oncall.set", None, {"team": team, "slots": len(slots)})
    return await store.set_on_call(team, slots)
