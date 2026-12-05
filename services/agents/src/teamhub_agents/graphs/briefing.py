"""Briefing agent: morning overnight-plus-today view for one team. Read-only, cards only."""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from teamhub_shared import audit
from teamhub_shared.models import AgentName, Card, CardKind, Source

from teamhub_agents.context import AgentContext
from teamhub_agents.wording import reword

AGENT = AgentName.briefing


class BriefingState(TypedDict, total=False):
    team: str
    thread_id: str
    facts: dict[str, Any]
    cards: list[Card]


def build_graph(ctx: AgentContext):
    llm = ctx.llm

    def gather(state: BriefingState) -> BriefingState:
        thread = state["thread_id"]
        runs = ctx.tools.call("ci.recent_runs", thread).items
        facts = {
            "changes": ctx.tools.call("change.upcoming", thread, hours=24).items,
            "failed_runs": [r for r in runs if r.status == "failed"],
            "alerts": ctx.tools.call("alerts.open", thread).items,
        }
        audit.record(
            AGENT,
            "read",
            state["thread_id"],
            {k: len(v) for k, v in facts.items()},
        )
        return {"facts": facts}

    def decide(state: BriefingState) -> BriefingState:
        f = state["facts"]
        n_changes, n_failed, n_alerts = len(f["changes"]), len(f["failed_runs"]), len(f["alerts"])
        urgency = min(100, 20 + 15 * n_failed + 25 * n_alerts + 5 * n_changes)
        if n_alerts:
            why = f"{n_alerts} open alert(s) since yesterday"
        elif n_failed:
            why = f"{n_failed} failed pipeline run(s) overnight"
        else:
            why = "Daily 08:00 briefing"
        card = Card(
            team=state["team"],
            agent=AGENT,
            thread_id=state["thread_id"],
            kind=CardKind.briefing,
            title=f"Today: {n_changes} change(s), {n_failed} failed run(s), {n_alerts} alert(s)",
            why=why,
            urgency=urgency,
            body={"changes": [c.model_dump(mode="json") for c in f["changes"]]},
            sources=[Source(system="change", ref=c.id) for c in f["changes"]]
            + [Source(system="ci", ref=r.id) for r in f["failed_runs"]]
            + [Source(system="alerts", ref=a.id) for a in f["alerts"]],
        )
        audit.record(
            AGENT, "conclude", state["thread_id"], {"card": card.title, "urgency": urgency}
        )
        return {"cards": [card]}

    def write(state: BriefingState) -> BriefingState:
        """Claude writes the card's words; the rules above already decided it."""
        facts = {k: [x.model_dump(mode="json") for x in v] for k, v in state["facts"].items()}
        return {"cards": [reword(llm, AGENT, c, facts) for c in state["cards"]]}

    g = StateGraph(BriefingState)
    g.add_node("gather", gather)
    g.add_node("decide", decide)
    g.add_node("write", write)
    g.add_edge(START, "gather")
    g.add_edge("gather", "decide")
    g.add_edge("decide", "write")
    g.add_edge("write", END)
    return g
