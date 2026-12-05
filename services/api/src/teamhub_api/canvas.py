"""Builds the single-screen canvas snapshot for one team."""

from teamhub_shared.models import (
    AREA_LABELS,
    AreaInfo,
    Briefing,
    CanvasSnapshot,
    Card,
    CardKind,
)
from teamhub_shared.parts import SparklinePart, StatPart, TextPart
from teamhub_shared.queries import QueryResolver

from teamhub_api.store import MemoryStore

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


def build_snapshot(store: MemoryStore, team: str) -> CanvasSnapshot:
    cards = store.list_cards(team)
    return CanvasSnapshot(
        team=team,
        team_name=store.team_names.get(team, team),
        briefing=briefing_from(cards),
        on_call=store.on_call.get(team, []),
        areas=[AreaInfo(id=a, label=label) for a, label in AREA_LABELS.items()],
        cards=[resolve_refs(c, store.resolver) for c in cards if c.kind != CardKind.briefing],
    )
