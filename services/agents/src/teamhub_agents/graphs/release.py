"""Release agent: watches change tickets and pipelines; drafts a release hold for review.

Shows the review pattern: the agent never holds a release itself. It drafts the action and pauses
with interrupt() until a named approver decides.
"""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from teamhub_shared import audit
from teamhub_shared.connectors.fake import FakeSystems
from teamhub_shared.llm import ClaudeJSON
from teamhub_shared.models import (
    AgentName,
    Area,
    Card,
    CardKind,
    ReviewDecision,
    ReviewRequest,
    Source,
)

from teamhub_agents.wording import reword

AGENT = AgentName.release


class ReleaseState(TypedDict, total=False):
    team: str
    thread_id: str  # change ticket ID
    change: dict[str, Any] | None
    failed_runs: list[str]
    cards: list[Card]
    review: ReviewRequest | None
    decision: ReviewDecision | None


def build_graph(systems: FakeSystems, llm: ClaudeJSON | None = None):
    def gather(state: ReleaseState) -> ReleaseState:
        changes = [c for c in systems.upcoming_changes(state["team"]) if c.id == state["thread_id"]]
        failed = [r.id for r in systems.recent_runs(state["team"]) if r.status == "failed"]
        audit.record(
            AGENT, "read", state["thread_id"], {"changes": len(changes), "failed": len(failed)}
        )
        change = changes[0].model_dump(mode="json") if changes else None
        return {"change": change, "failed_runs": failed}

    def decide(state: ReleaseState) -> ReleaseState:
        change = state.get("change")
        if not change:
            return {"cards": [], "review": None}
        failed = state.get("failed_runs", [])
        at_risk = bool(failed)
        card = Card(
            team=state["team"],
            agent=AGENT,
            thread_id=state["thread_id"],
            kind=CardKind.release_slipping if at_risk else CardKind.go_no_go,
            title=f"{change['id']} {change['title']}: {'at risk' if at_risk else 'on track'}",
            why=(
                f"Window opens soon and {len(failed)} pipeline run(s) failed"
                if at_risk
                else "Release window opens within 24 hours"
            ),
            urgency=85 if at_risk else 50,
            area=Area.changes,
            owner=change.get("approver"),
            expires_at=change["window_end"],
            parts=[
                {"type": "countdown", "label": "Window opens", "at": change["window_start"]},
                {
                    "type": "status_list",
                    "title": "Go/no-go gates",
                    "items": [
                        {"label": "Change approved", "status": "ok", "detail": change["status"]},
                        {
                            "label": "Main green",
                            "status": "fail" if failed else "ok",
                            "detail": ", ".join(failed) or None,
                        },
                    ],
                },
            ],
            sources=[Source(system="change", ref=change["id"])]
            + [Source(system="ci", ref=r) for r in failed],
        )
        review = None
        if at_risk:
            review = ReviewRequest(
                action="hold_release",
                approver=change.get("approver") or "release-manager",
                draft={"change_id": change["id"], "message": f"Hold {change['id']}: main is red"},
                reason=card.why,
            )
            audit.record(AGENT, "propose", state["thread_id"], review.model_dump())
        return {"cards": [card], "review": review}

    def write(state: ReleaseState) -> ReleaseState:
        """Claude writes the card's words; urgency, gates and the review stay as decided."""
        facts = {"change": state.get("change"), "failed_runs": state.get("failed_runs", [])}
        return {"cards": [reword(llm, AGENT, c, facts) for c in state.get("cards", [])]}

    def route(state: ReleaseState) -> str:
        return "review" if state.get("review") else END

    def review(state: ReleaseState) -> ReleaseState:
        raw = interrupt(state["review"].model_dump())
        decision = ReviewDecision.model_validate(raw)
        audit.record(
            AGENT,
            f"review.{decision.decision}",
            state["thread_id"],
            {"reviewer": decision.reviewer, "action": state["review"].action},
        )
        # Executing the approved action belongs to a separate executor with its own permissions.
        return {"decision": decision}

    g = StateGraph(ReleaseState)
    g.add_node("gather", gather)
    g.add_node("decide", decide)
    g.add_node("write", write)
    g.add_node("review", review)
    g.add_edge(START, "gather")
    g.add_edge("gather", "decide")
    g.add_edge("decide", "write")
    g.add_conditional_edges("write", route, ["review", END])
    g.add_edge("review", END)
    return g
