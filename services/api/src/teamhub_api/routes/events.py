"""The event layer's front door (docs/event-layer.md).

Adapters at the edge turn what a system of record says into a ``HubEvent`` and post it here. The
API stores each event once (by ``key``) and hands it to the bus; it never wakes an agent itself,
because agents run in the worker process.
"""

import asyncio
import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from teamhub_shared import audit
from teamhub_shared.config import Settings, get_settings
from teamhub_shared.models import HUB_ONLY_EVENTS, HUB_SOURCE, EventAccepted, HubEvent

from teamhub_api.deps import PublisherDep, StoreDep

router = APIRouter(prefix="/v1/events", tags=["events"])

SettingsDep = Annotated[Settings, Depends(get_settings)]


def event_source_identity(
    settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> str:
    """Checks the adapter's bearer token when one is configured."""
    token = settings.events_ingest_token
    if token is None:
        if settings.env != "local":
            raise HTTPException(503, "events are refused until an ingest token is configured")
        return "event-adapter"
    expected = f"Bearer {token.get_secret_value()}"
    if authorization is None or not hmac.compare_digest(authorization, expected):
        raise HTTPException(401, "missing or wrong ingest token")
    return "event-adapter"


SourceDep = Annotated[str, Depends(event_source_identity)]


@router.post("", response_model=EventAccepted, status_code=202)
async def accept_event(
    event: HubEvent, store: StoreDep, publisher: PublisherDep, actor: SourceDep
) -> EventAccepted:
    """Accept one normalised event. A replay of a known ``key`` is accepted and wakes nobody.

    ``ReviewDecided`` is refused here: only the hub creates it, after it has checked that the
    signed-in person is the review's named approver (``routes/reviews.py``). Accepting one from
    outside would let any caller approve an agent's review.
    """
    if event.type in HUB_ONLY_EVENTS or event.source == HUB_SOURCE:
        # "hub" as a source is the hub's own name: an outside caller using it could claim the
        # key of an event the hub is about to create, which would then be dropped as a duplicate.
        # Also the incident events agents emit: accepting one from outside would let any caller
        # wake the orchestrator or fold another agent's card.
        audit.record(actor, "event.refused", event.ref, {"key": event.key, "type": event.type})
        raise HTTPException(403, f"{event.type.value} from 'hub' comes only from the hub itself")
    try:
        return await publisher.accept(store, event, actor)
    except Exception as exc:
        raise HTTPException(
            503, "the event bus refused the event; retry with the same raw_id"
        ) from exc


@router.get("", response_model=list[HubEvent])
async def list_events(
    store: StoreDep, team: str, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[HubEvent]:
    """Recent events for a team, newest first."""
    return await store.list_hub_events(team, limit)


@router.get("/pull", response_model=list[HubEvent])
async def pull_events(
    store: StoreDep,
    publisher: PublisherDep,
    settings: SettingsDep,
    wait: Annotated[float, Query(ge=0, le=30)] = 20,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[HubEvent]:
    """Local stand-in for the worker's SQS queue: undelivered events, oldest first.

    Long-polls up to ``wait`` seconds. Each event is handed out once. Only when env=local and
    TEAMHUB_EVENT_BUS=local; in production the worker reads SQS.
    """
    if settings.env != "local" or not publisher.local:
        raise HTTPException(404, "the local event queue is off; events go to EventBridge")
    store.new_events.clear()  # before claiming, so an event stored meanwhile still wakes us
    events = await store.claim_hub_events(limit)
    if events or wait == 0:
        return events
    try:
        await asyncio.wait_for(store.new_events.wait(), timeout=wait)
    except TimeoutError:
        return []
    return await store.claim_hub_events(limit)
