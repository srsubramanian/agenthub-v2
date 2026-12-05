from fastapi import APIRouter
from teamhub_shared import audit
from teamhub_shared.models import (
    AskRequest,
    CanvasEdit,
    CanvasEvent,
    CanvasSnapshot,
    OnCallSlot,
    Workstream,
)

from teamhub_api import editing, ownership
from teamhub_api.canvas import build_snapshot, resolve_refs
from teamhub_api.deps import AssistantDep, StoreDep, UserDep

router = APIRouter(prefix="/v1/teams", tags=["teams"])


@router.get("/{team}/canvas", response_model=CanvasSnapshot)
async def get_canvas(team: str, store: StoreDep, user: UserDep) -> CanvasSnapshot:
    """The single-screen canvas: briefing strip, on-call, the ten areas and their cards, with the
    caller's own unshared edits on top (tagged with ``private_edit_id``)."""
    viewer = None if user == "anonymous" else user
    return await build_snapshot(store, team, viewer)


@router.post("/{team}/ask", response_model=CanvasEdit, status_code=201)
async def ask(
    team: str, body: AskRequest, store: StoreDep, assistant: AssistantDep, user: UserDep
) -> CanvasEdit:
    """Ask the canvas assistant for a change, in words. With a ``selection`` the change may only
    touch the selected card or part. Returns a private preview; nothing changes for the team until
    the author shares it. Real-world actions come back as a review for a named approver."""
    edit = await editing.ask(store, assistant, team, user, body)
    # Show previews with data refs filled in, like the canvas does. The stored edit keeps the refs.
    return edit.model_copy(
        update={"preview": [resolve_refs(c, store.resolver) for c in edit.preview]}
    )


@router.get("/{team}/events", response_model=list[CanvasEvent])
async def events(team: str, store: StoreDep, limit: int = 200) -> list[CanvasEvent]:
    """What happened on the canvas, newest first (append-only log; feeds history views)."""
    return await store.events(team, limit=min(max(limit, 1), 1000))


@router.put("/{team}/on-call", response_model=list[OnCallSlot])
async def set_on_call(team: str, slots: list[OnCallSlot], store: StoreDep) -> list[OnCallSlot]:
    """Internal: the Briefing agent posts who is on call. Production workers write to Aurora."""
    audit.record("briefing", "oncall.set", None, {"team": team, "slots": len(slots)})
    return await store.set_on_call(team, slots)


@router.get("/{team}/workstreams", response_model=list[Workstream])
async def list_workstreams(team: str, store: StoreDep) -> list[Workstream]:
    """Who owns which slice of each area. Areas with none defined get one unowned default."""
    return await ownership.team_workstreams(store, team)


@router.put("/{team}/workstreams", response_model=list[Workstream])
async def define_workstreams(
    team: str, workstreams: list[Workstream], store: StoreDep, user: UserDep
) -> list[Workstream]:
    """Internal: set the team's workstreams (order matters: an area's first is its default).
    Existing owners are kept unless the definition names one."""
    audit.record(user, "workstreams.define", None, {"team": team, "count": len(workstreams)})
    return await store.define_workstreams(team, workstreams, actor=user)


@router.post("/{team}/workstreams/{ws_id}/claim", response_model=Workstream)
async def claim_workstream(team: str, ws_id: str, store: StoreDep, user: UserDep) -> Workstream:
    """Claim an unowned workstream. Takes effect at once; the team lead is told and can undo it."""
    return await ownership.claim(store, team, ws_id, user)


@router.post("/{team}/workstreams/{ws_id}/release", response_model=Workstream)
async def release_workstream(team: str, ws_id: str, store: StoreDep, user: UserDep) -> Workstream:
    """The owner gives a workstream up, or the team lead undoes a claim."""
    return await ownership.release(store, team, ws_id, user)
