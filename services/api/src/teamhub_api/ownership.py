"""Workstream ownership: who owns which slice of an area, claiming, and who may change a card.

Decided with the team (2026-12-05):

- Ownership is per workstream inside an area (an area can be split between people).
- Anyone can claim an unowned workstream. It takes effect at once; the team lead is told and can
  undo it. A workstream someone owns is handed off by its owner, not claimed from under them.
- Only the owner changes a workstream's cards on the team canvas. Everyone else can read, ask,
  watch and add notes, and can still keep a private change for themselves.
"""

from fastapi import HTTPException
from teamhub_shared import audit
from teamhub_shared.config import get_settings
from teamhub_shared.models import (
    AREA_LABELS,
    AgentName,
    Area,
    Card,
    InboxItem,
    InboxKind,
    Workstream,
)

from teamhub_api.store import Store


def default_id(area: Area) -> str:
    return area.value.replace("_", "-")


async def team_workstreams(store: Store, team: str) -> list[Workstream]:
    """The team's workstreams, plus an unowned default for any area that has none defined."""
    defined = await store.list_workstreams(team)
    covered = {w.area for w in defined}
    implicit = [
        Workstream(id=default_id(a), team=team, area=a, label=AREA_LABELS[a])
        for a in Area
        if a not in covered
    ]
    return defined + implicit


def card_workstream(card: Card, workstreams: list[Workstream]) -> Workstream | None:
    """The workstream a card belongs to: the one it names in its area, else the area's first."""
    if card.area is None:
        return None
    in_area = [w for w in workstreams if w.area == card.area]
    named = next((w for w in in_area if w.id == card.workstream), None)
    return named or (in_area[0] if in_area else None)


def may_change(card: Card, workstreams: list[Workstream], user: str) -> Workstream | None:
    """None if ``user`` may change the card on the team canvas, else the workstream blocking it."""
    ws = card_workstream(card, workstreams)
    if ws is None or ws.owner is None or ws.owner == user:
        return None
    return ws


def team_lead(team: str) -> str | None:
    return get_settings().team_leads.get(team)


async def _find(store: Store, team: str, ws_id: str) -> Workstream:
    ws = next((w for w in await team_workstreams(store, team) if w.id == ws_id), None)
    if ws is None:
        raise HTTPException(404, "workstream not found")
    return ws


async def claim(store: Store, team: str, ws_id: str, user: str) -> Workstream:
    """Take an unowned workstream. Takes effect at once; the lead is told and can undo it."""
    if user == "anonymous":
        raise HTTPException(401, "sign in to claim a workstream")
    ws = await _find(store, team, ws_id)
    if ws.owner == user:
        return ws
    if ws.owner is not None:
        raise HTTPException(409, f"{ws.label} is owned by {ws.owner}; ask them to hand it off")
    claimed = await store.set_owner(ws, user, actor=user, change="claimed")
    audit.record(user, "workstream.claim", None, {"team": team, "workstream": ws.id})
    lead = team_lead(team)
    if lead and lead != user:
        await store.add_inbox(
            InboxItem(
                person=lead,
                agent=AgentName.assistant,
                thread_id=f"WS-{team}-{ws.id}",
                kind=InboxKind.notify,
                title=f"{user} claimed {ws.label}",
                payload={"team": team, "workstream": ws.id, "can_undo": True},
            )
        )
    return claimed


async def release(store: Store, team: str, ws_id: str, user: str) -> Workstream:
    """Give a workstream up (its owner) or undo a claim (the team lead)."""
    ws = await _find(store, team, ws_id)
    if ws.owner is None:
        return ws
    lead = team_lead(team)
    if user not in {ws.owner, lead}:
        raise HTTPException(403, "only the owner or the team lead can release a workstream")
    change = "released" if user == ws.owner else "claim_undone"
    released = await store.set_owner(ws, None, actor=user, change=change)
    audit.record(user, f"workstream.{change}", None, {"team": team, "workstream": ws.id})
    return released
