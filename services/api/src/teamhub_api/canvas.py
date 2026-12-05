"""Builds the single-screen canvas snapshot for one team."""

from teamhub_shared.config import get_settings
from teamhub_shared.models import (
    AREA_LABELS,
    AreaInfo,
    Briefing,
    CanvasSnapshot,
    Card,
    CardKind,
    EditStatus,
)
from teamhub_shared.parts import SparklinePart, StatPart, TextPart
from teamhub_shared.queries import QueryResolver

from teamhub_api.editing import viewer_cards
from teamhub_api.ownership import card_workstream, team_lead, team_workstreams
from teamhub_api.store import Store, sort_cards

QUIET = Briefing(headline="All quiet. Nothing needs the team right now.")


def resolve_refs(card: Card, resolver: QueryResolver) -> Card:
    """Fill data parts that reference an approved query. Unresolvable refs become plain text."""
    if not any(getattr(p, "data_ref", None) for p in card.parts):
        return card
    parts = []
    for part in card.parts:
        ref = getattr(part, "data_ref", None)
        value = resolver.resolve(ref) if ref is not None else None
        if isinstance(part, StatPart) and ref is not None and part.value is None:
            if isinstance(value, list):
                value = value[-1] if value else None
            if value is None:
                parts.append(TextPart(text=part.fallback or f"{part.label}: no data yet"))
                continue
            part = part.model_copy(update={"value": value})
        elif isinstance(part, SparklinePart) and ref is not None and not part.points:
            if not isinstance(value, list) or not value:
                parts.append(TextPart(text=part.fallback or f"{part.label}: no data yet"))
                continue
            part = part.model_copy(update={"points": value})
        parts.append(part)
    return card.model_copy(update={"parts": parts})


def briefing_from(cards: list[Card]) -> Briefing:
    briefs = [c for c in cards if c.kind == CardKind.briefing]
    if not briefs:
        return QUIET
    latest = max(briefs, key=lambda c: c.created_at)
    detail = next((p.text for p in latest.parts if isinstance(p, TextPart)), None)
    return Briefing(headline=latest.title, detail=detail, card_id=latest.id, at=latest.created_at)


async def build_snapshot(store: Store, team: str, viewer: str | None = None) -> CanvasSnapshot:
    """The team's canvas as ``viewer`` sees it: team cards plus the viewer's own kept edits."""
    cards = sort_cards([c for c in await viewer_cards(store, team, viewer) if not c.hidden])
    workstreams = await team_workstreams(store, team)

    def placed(card: Card) -> Card:
        ws = card_workstream(card, workstreams)
        return card.model_copy(update={"workstream": ws.id}) if ws else card

    my_edits = (
        await store.list_edits(team, author=viewer, statuses={EditStatus.kept}) if viewer else []
    )
    return CanvasSnapshot(
        team=team,
        team_name=await store.team_name(team),
        briefing=briefing_from(cards),
        on_call=await store.get_on_call(team),
        areas=[
            AreaInfo(id=a, label=label, workstreams=[w for w in workstreams if w.area == a])
            for a, label in AREA_LABELS.items()
        ],
        cards=[
            placed(resolve_refs(c, store.resolver)) for c in cards if c.kind != CardKind.briefing
        ],
        viewer=viewer,
        my_edits=my_edits,
        notes=await store.list_notes(team),
        lead=team_lead(team),
        break_in_urgency=get_settings().break_in_urgency,
    )
