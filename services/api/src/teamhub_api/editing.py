"""Canvas edits end to end: ask, keep, share, discard, undo.

Edits start private: only the author sees a kept edit (the "only you see this" tag). Sharing
applies the edit's ops to the team's cards as new card versions, recorded with the author and their
words. Undo writes the previous version back as a newer version; history is never rewritten.
"""

from fastapi import HTTPException
from teamhub_shared import audit
from teamhub_shared.config import get_settings
from teamhub_shared.editing import apply_ops
from teamhub_shared.edits import ReviewAction, op_adapter
from teamhub_shared.models import (
    AgentName,
    Area,
    AskRequest,
    CanvasEdit,
    Card,
    EditStatus,
    InboxItem,
    InboxKind,
    Visibility,
)
from teamhub_shared.parts import catalog_schema, looks_like_pan
from teamhub_shared.queries import APPROVED_QUERIES

from teamhub_api.assistant.graph import Assistant
from teamhub_api.ownership import may_change, team_workstreams
from teamhub_api.store import Store

OPEN = {EditStatus.preview, EditStatus.kept}


def overlay(cards: list[Card], edits: list[CanvasEdit]) -> list[Card]:
    """The viewer's own kept edits over the team's cards. Ops that no longer fit are skipped."""
    by_id = {c.id: c for c in cards}
    for edit in edits:
        changed, _, _ = apply_ops(by_id, edit.ops)
        for cid, card in changed.items():
            by_id[cid] = card.model_copy(update={"private_edit_id": edit.id})
    return [by_id[c.id] for c in cards]


async def viewer_cards(store: Store, team: str, viewer: str | None) -> list[Card]:
    """All of a team's cards (hidden ones included) as this viewer sees them."""
    cards = await store.list_cards(team, include_hidden=True)
    if not viewer:
        return cards
    mine = await store.list_edits(team, author=viewer, statuses={EditStatus.kept})
    return overlay(cards, mine)


def _compact(card: Card) -> dict:
    return card.model_dump(
        mode="json",
        include={
            "id",
            "title",
            "why",
            "urgency",
            "area",
            "kind",
            "parts",
            "pinned",
            "hidden",
            "owner",
            "thread_id",
        },
    )


def build_context(body: AskRequest, cards: list[Card]) -> dict:
    """Everything the model sees: the words, the selection, the cards in scope and the catalog."""
    return {
        "request": body.request,
        "selection": body.selection.model_dump() if body.selection else None,
        "cards": [_compact(c) for c in cards],
        "areas": [a.value for a in Area],
        "part_schema": catalog_schema(),
        "op_schema": op_adapter.json_schema(),
        "review_actions": [a.value for a in ReviewAction],
        "approved_queries": sorted(APPROVED_QUERIES),
    }


async def ask(
    store: Store, assistant: Assistant, team: str, author: str, body: AskRequest
) -> CanvasEdit:
    if looks_like_pan(body.request):
        raise HTTPException(422, "The request looks like it holds a card number. Remove it.")
    cards = await viewer_cards(store, team, author)
    selected = None
    if body.selection and body.selection.card_id:
        selected = next((c for c in cards if c.id == body.selection.card_id), None)
        if selected is None:
            raise HTTPException(404, "selected card is not on this canvas")
        if body.selection.part_index is not None and body.selection.part_index >= len(
            selected.parts
        ):
            raise HTTPException(404, "selected part is not on this card")
    in_scope = [selected] if selected else cards
    edit = CanvasEdit(
        team=team,
        author=author,
        request=body.request,
        selection=body.selection,
        base_versions={c.id: c.version for c in in_scope},
    )
    run_thread_id = f"{selected.thread_id if selected else team}/ask/{edit.id}"
    result = await assistant.run(
        {
            "run_thread_id": run_thread_id,
            "team": team,
            "author": author,
            "request": body.request,
            "selection": body.selection.model_dump() if body.selection else None,
            "context": build_context(body, in_scope),
            "cards": {c.id: c.model_dump(mode="json") for c in in_scope},
            "default_approver": get_settings().default_approver,
        }
    )
    edit = edit.model_copy(
        update={
            "summary": result.get("summary", ""),
            "ops": [op_adapter.validate_python(op) for op in result.get("ops", [])],
            "issues": result.get("issues", []),
            "preview": [Card.model_validate(c) for c in result.get("preview", [])],
            "model": result.get("model", assistant.model.name),
        }
    )
    review = result.get("review")
    if review:
        edit = edit.model_copy(
            update={
                "status": EditStatus.review_requested,
                "visibility": Visibility.team,
                "review_thread_id": run_thread_id,
                "approver": review["approver"],
            }
        )
        card = next(c for c in in_scope if c.id == result["review_card_id"])
        await store.add_inbox(
            InboxItem(
                person=review["approver"],
                agent=AgentName.assistant,
                thread_id=card.thread_id,
                kind=InboxKind.review,
                title=f"{review['action'].replace('_', ' ').capitalize()}: {card.title}"[:200],
                payload=review | {"run_thread_id": run_thread_id, "edit_id": edit.id},
                approver=review["approver"],
            )
        )
    elif not edit.preview:
        edit = edit.model_copy(update={"status": EditStatus.empty})
    audit.record(
        author,
        "edit.ask",
        run_thread_id,
        {"edit_id": edit.id, "status": edit.status.value, "ops": len(edit.ops)},
    )
    return await store.save_edit(edit, actor=author)


async def _load(store: Store, edit_id: str) -> CanvasEdit:
    edit = await store.get_edit(edit_id)
    if edit is None:
        raise HTTPException(404, "edit not found")
    return edit


def _author_only(edit: CanvasEdit, user: str) -> None:
    if edit.author != user:
        raise HTTPException(403, "only the author can keep, share or discard their own change")


def _expect(edit: CanvasEdit, allowed: set[EditStatus]) -> None:
    if edit.status not in allowed:
        raise HTTPException(409, f"edit is {edit.status.value}")


async def keep(store: Store, edit_id: str, user: str) -> CanvasEdit:
    edit = await _load(store, edit_id)
    _author_only(edit, user)
    _expect(edit, {EditStatus.preview})
    audit.record(user, "edit.keep", None, {"edit_id": edit.id})
    return await store.save_edit(edit.model_copy(update={"status": EditStatus.kept}), actor=user)


async def discard(store: Store, edit_id: str, user: str) -> CanvasEdit:
    edit = await _load(store, edit_id)
    _author_only(edit, user)
    _expect(edit, OPEN)
    audit.record(user, "edit.discard", None, {"edit_id": edit.id})
    return await store.save_edit(
        edit.model_copy(update={"status": EditStatus.discarded}), actor=user
    )


async def share(store: Store, edit_id: str, user: str) -> CanvasEdit:
    """Apply the edit to the team's cards. Re-applies the ops to the current versions, so a card
    that changed since the preview still gets the edit if it fits; if not, nothing is applied."""
    edit = await _load(store, edit_id)
    _author_only(edit, user)
    _expect(edit, OPEN)
    current: dict[str, Card] = {}
    for cid in {op.card_id for op in edit.ops}:
        card = await store.get_card(cid)
        if card is not None and card.team == edit.team:
            current[cid] = card
    workstreams = await team_workstreams(store, edit.team)
    for card in current.values():
        blocked = may_change(card, workstreams, user)
        if blocked is not None:
            raise HTTPException(
                403,
                f"only {blocked.owner} can change cards in {blocked.label} on the team canvas; "
                "keep the change for yourself, ask them, or add a note",
            )
    changed, _, issues = apply_ops(current, edit.ops)
    if issues:
        raise HTTPException(409, "the canvas changed and this edit no longer fits: " + issues[0])
    applied: dict[str, int] = {}
    for card in changed.values():
        saved = await store.save_card(
            card, author=user, change="edit.share", request=edit.request, edit_id=edit.id
        )
        applied[saved.id] = saved.version
    audit.record(user, "edit.share", None, {"edit_id": edit.id, "versions": applied})
    return await store.save_edit(
        edit.model_copy(
            update={
                "status": EditStatus.shared,
                "visibility": Visibility.team,
                "applied_versions": applied,
            }
        ),
        actor=user,
    )


async def undo(store: Store, edit_id: str, user: str) -> CanvasEdit:
    """Undo a shared edit by writing each card's previous version back as a new version.

    Refuses if a card changed after the edit (undo the later change first), so undo never throws
    away someone else's work.
    """
    edit = await _load(store, edit_id)
    if edit.status in OPEN:
        return await discard(store, edit_id, user)
    _expect(edit, {EditStatus.shared})
    restores: list[Card] = []
    for cid, version in edit.applied_versions.items():
        card = await store.get_card(cid)
        if card is None or card.version != version:
            raise HTTPException(
                409, "the card changed after this edit; undo the later change first"
            )
        history = await store.card_versions(cid)
        previous = next((v.card for v in history if v.version == version - 1), None)
        if previous is None:
            raise HTTPException(409, "no earlier version to go back to")
        restores.append(previous)
    for card in restores:
        await store.save_card(
            card, author=user, change="edit.undo", request=f"Undo: {edit.request}", edit_id=edit.id
        )
    audit.record(user, "edit.undo", None, {"edit_id": edit.id})
    return await store.save_edit(edit.model_copy(update={"status": EditStatus.undone}), actor=user)
