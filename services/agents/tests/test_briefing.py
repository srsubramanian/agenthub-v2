from langgraph.checkpoint.memory import InMemorySaver
from teamhub_agents.context import context_for
from teamhub_agents.graphs import briefing
from teamhub_agents.specs import BY_NAME
from teamhub_shared import audit
from teamhub_shared.connectors.fake import FakeSystems, demo_systems
from teamhub_shared.models import AgentName


def _run(systems):
    graph = briefing.build_graph(context_for(BY_NAME[AgentName.briefing], systems)).compile(
        checkpointer=InMemorySaver()
    )
    cfg = {"configurable": {"thread_id": "briefing:payments-core:2026-12-05"}}
    return graph.invoke(
        {"team": "payments-core", "thread_id": "briefing:payments-core:2026-12-05"}, cfg
    )


def test_quiet_day_is_low_urgency():
    out = _run(FakeSystems())
    (card,) = out["cards"]
    assert card.urgency < 50
    assert card.why == "Daily 08:00 briefing"


def test_failed_run_raises_urgency_and_is_audited():
    sink = audit.MemoryAuditSink()
    audit.set_sink(sink)
    out = _run(demo_systems())
    (card,) = out["cards"]
    assert "failed pipeline" in card.why
    assert {s.system for s in card.sources} == {"change", "ci"}
    assert [e.action for e in sink.entries] == [
        "tool.call",
        "tool.call",
        "tool.call",
        "read",
        "conclude",
    ]
