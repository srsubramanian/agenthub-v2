from fastapi import APIRouter, HTTPException
from teamhub_shared.models import CanvasEdit

from teamhub_api import editing
from teamhub_api.deps import StoreDep, UserDep

router = APIRouter(prefix="/v1/edits", tags=["edits"])


@router.get("/{edit_id}", response_model=CanvasEdit)
async def get_edit(edit_id: str, store: StoreDep, user: UserDep) -> CanvasEdit:
    edit = await store.get_edit(edit_id)
    if edit is None or (edit.visibility == "private" and edit.author != user):
        raise HTTPException(404, "edit not found")
    return edit


@router.post("/{edit_id}/keep", response_model=CanvasEdit)
async def keep(edit_id: str, store: StoreDep, user: UserDep) -> CanvasEdit:
    """Keep a preview as the author's own view ("only you see this")."""
    return await editing.keep(store, edit_id, user)


@router.post("/{edit_id}/share", response_model=CanvasEdit)
async def share(edit_id: str, store: StoreDep, user: UserDep) -> CanvasEdit:
    """Apply the author's edit to the team canvas, as new card versions."""
    return await editing.share(store, edit_id, user)


@router.post("/{edit_id}/discard", response_model=CanvasEdit)
async def discard(edit_id: str, store: StoreDep, user: UserDep) -> CanvasEdit:
    """Throw away a preview or a kept, unshared edit."""
    return await editing.discard(store, edit_id, user)


@router.post("/{edit_id}/undo", response_model=CanvasEdit)
async def undo(edit_id: str, store: StoreDep, user: UserDep) -> CanvasEdit:
    """Undo: discards an unshared edit, or puts back the cards a shared edit changed."""
    return await editing.undo(store, edit_id, user)
