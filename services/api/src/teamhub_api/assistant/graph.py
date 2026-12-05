"""LangGraph run for one request to the canvas assistant.

``plan`` (model proposes ops) -> ``check`` (server validates, scopes and previews) -> optional
``review`` (LangGraph ``interrupt``: a real-world action waits for a named approver) -> end.

The run never changes a card or an outside system. It returns a preview; the person keeps, shares
or discards it through the API. An approved review is recorded; executing it belongs to a separate
executor with its own permissions, which lands with the review inbox.
"""

from typing import Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from teamhub_shared import audit
from teamhub_shared.approvers import approver_for
from teamhub_shared.editing import apply_ops
from teamhub_shared.edits import RequestAction, Selection, parse_ops
from teamhub_shared.models import AgentName, Card, ReviewDecision, ReviewRequest

from teamhub_api.assistant.models import EditModel

AGENT = AgentName.assistant


class AskState(TypedDict, total=False):
    run_thread_id: str
    team: str
    author: str
    request: str
    selection: dict[str, Any] | None
    context: dict[str, Any]
    cards: dict[str, dict[str, Any]]  # cards in scope, by ID (JSON)
    on_call: list[dict[str, Any]]  # the team's on-call schedule, for approver routing
    raw: dict[str, Any]
    model: str
    summary: str
    ops: list[dict[str, Any]]
    issues: list[str]
    preview: list[dict[str, Any]]
    review: dict[str, Any] | None
    review_card_id: str | None
    decision: dict[str, Any] | None


def build_graph(model: EditModel) -> StateGraph:
    async def plan(state: AskState) -> AskState:
        audit.record(
            AGENT,
            "assistant.read",
            state["run_thread_id"],
            {"author": state["author"], "cards": sorted(state["cards"]), "model": model.name},
        )
        raw = await model.propose(state["context"])
        return {"raw": raw, "model": str(raw.get("model") or model.name)}

    async def check(state: AskState) -> AskState:
        raw = state.get("raw") or {}
        selection = Selection.model_validate(state["selection"]) if state.get("selection") else None
        ops, issues = parse_ops(raw.get("ops"), selection)
        cards = {cid: Card.model_validate(c) for cid, c in state["cards"].items()}
        changed, applied, more = apply_ops(cards, ops)
        issues += more
        summary = str(raw.get("summary") or "")[:280]
        review = None
        review_card_id = None
        action = next((op for op in applied if isinstance(op, RequestAction)), None)
        if action is not None:
            card = cards[action.card_id]
            review_card_id = card.id
            approver = approver_for(
                action.action.value,
                card.team,
                shifts=state.get("on_call") or [],
                card_owner=card.owner,
            )
            review = ReviewRequest(
                action=action.action.value,
                approver=approver.handle,
                approver_role=approver.role,
                draft={
                    "card_id": card.id,
                    "thread_id": card.thread_id,
                    "title": card.title,
                    "requested_by": state["author"],
                    "request": state["request"],
                },
                reason=action.reason,
            ).model_dump(mode="json")
        audit.record(
            AGENT,
            "assistant.propose",
            state["run_thread_id"],
            {
                "ops": [op.model_dump(mode="json") for op in applied],
                "issues": issues,
                "review": review,
            },
        )
        return {
            "summary": summary,
            "ops": [op.model_dump(mode="json") for op in applied],
            "issues": issues,
            "preview": [c.model_dump(mode="json") for c in changed.values()],
            "review": review,
            "review_card_id": review_card_id,
        }

    def route(state: AskState) -> str:
        return "review" if state.get("review") else END

    async def review(state: AskState) -> AskState:
        raw = interrupt(state["review"])
        decision = ReviewDecision.model_validate(raw)
        audit.record(
            AGENT,
            f"review.{decision.decision}",
            state["run_thread_id"],
            {"reviewer": decision.reviewer, "action": state["review"]["action"]},
        )
        return {"decision": decision.model_dump(mode="json")}

    g = StateGraph(AskState)
    g.add_node("plan", plan)
    g.add_node("check", check)
    g.add_node("review", review)
    g.add_edge(START, "plan")
    g.add_edge("plan", "check")
    g.add_conditional_edges("check", route, ["review", END])
    g.add_edge("review", END)
    return g


class Assistant:
    """Compiled assistant graph plus its checkpointer (memory locally, Postgres with a database)."""

    def __init__(self, model: EditModel, checkpointer: BaseCheckpointSaver) -> None:
        self.model = model
        self.graph = build_graph(model).compile(checkpointer=checkpointer)

    async def run(self, state: AskState) -> dict[str, Any]:
        config = {"configurable": {"thread_id": state["run_thread_id"]}}
        return await self.graph.ainvoke(state, config)

    async def resume(self, run_thread_id: str, decision: ReviewDecision) -> dict[str, Any]:
        config = {"configurable": {"thread_id": run_thread_id}}
        return await self.graph.ainvoke(Command(resume=decision.model_dump(mode="json")), config)
