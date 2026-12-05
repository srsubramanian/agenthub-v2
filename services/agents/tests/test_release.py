from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from teamhub_agents.graphs import release
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.models import CardKind, ReviewDecision

CFG = {"configurable": {"thread_id": "CHG-1042"}}


def _graph():
    return release.build_graph(demo_systems()).compile(checkpointer=InMemorySaver())


def test_red_main_pauses_for_named_approver():
    graph = _graph()
    out = graph.invoke({"team": "payments-core", "thread_id": "CHG-1042"}, CFG)
    card = out["cards"][0]
    assert card.kind == CardKind.release_slipping
    assert card.area == "changes"
    assert [p.type for p in card.parts] == ["countdown", "status_list"]
    assert card.part_issues == []
    (intr,) = out["__interrupt__"]
    assert intr.value["action"] == "hold_release"
    assert intr.value["approver"] == "release-manager"


def test_resume_with_decision_completes_run():
    graph = _graph()
    graph.invoke({"team": "payments-core", "thread_id": "CHG-1042"}, CFG)
    decision = ReviewDecision(decision="reject", reviewer="sam", comment="known flaky test")
    out = graph.invoke(Command(resume=decision.model_dump()), CFG)
    assert out["decision"].decision == "reject"
    assert "__interrupt__" not in out


def test_unknown_change_emits_nothing():
    graph = _graph()
    out = graph.invoke(
        {"team": "payments-core", "thread_id": "CHG-0000"},
        {"configurable": {"thread_id": "CHG-0000"}},
    )
    assert out["cards"] == []
    assert "__interrupt__" not in out
