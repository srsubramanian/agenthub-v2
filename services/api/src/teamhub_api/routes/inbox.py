from fastapi import APIRouter
from teamhub_shared.models import InboxItem

from teamhub_api.deps import StoreDep

router = APIRouter(prefix="/v1/inbox", tags=["inbox"])


@router.get("/{person}", response_model=list[InboxItem])
async def inbox(person: str, store: StoreDep) -> list[InboxItem]:
    """A person's inbox: reviews waiting for them, newest first."""
    return await store.list_inbox(person)
