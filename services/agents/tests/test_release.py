from datetime import UTC, datetime, timedelta

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from teamhub_agents.context import context_for
from teamhub_agents.graphs import release
from teamhub_agents.specs import BY_NAME
from teamhub_shared import sample_events
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.models import AgentName, CardKind, ReviewDecision

CFG = {"configurable": {"thread_id": "CHG-1042"}}
START = {"team": "payments-core", "thread_id": "CHG-1042"}


def _graph():
    return release.build_graph(context_for(BY_NAME[AgentName.release], demo_systems())).compile(
        checkpointer=InMemorySaver()
    )


def _gates(card) -> dict[str, str]:
    (gates,) = [p for p in card.parts if p.type == "status_list"]
    return {i.label: i.status for i in gates.items}


def test_red_main_pauses_for_named_approver():
    graph = _graph()
    out = graph.invoke(START, CFG)
    card = out["cards"][0]
    assert card.kind == CardKind.release_slipping
    assert card.area == "changes"
    assert [p.type for p in card.parts][:2] == ["countdown", "status_list"]
    assert _gates(card)["Main green"] == "fail"
    assert card.part_issues == []
    (intr,) = out["__interrupt__"]
    assert intr.value["action"] == "hold_release"
    assert intr.value["approver"] == "dana.k"  # the release manager, not the change approver
    assert intr.value["approver_role"] == "release_manager"
    assert "dana.k, the release manager" in str(card.model_dump())


def test_resume_with_decision_completes_run():
    graph = _graph()
    graph.invoke(START, CFG)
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


def _event(graph, event):
    return graph.invoke(START | {"event": event.model_dump(mode="json")}, CFG)


def test_green_build_event_puts_the_release_back_on_track():
    graph = _graph()
    out = _event(graph, sample_events.build(True, run_id="run-905"))
    card = out["cards"][0]
    assert card.kind == CardKind.go_no_go and card.urgency == 50
    assert card.title.endswith("on track")
    assert _gates(card)["Main green"] == "ok"
    assert "__interrupt__" not in out
    timeline = next(p for p in card.parts if p.type == "timeline")
    assert timeline.events[-1].label.startswith("Build passed: run-905")


def test_thread_remembers_earlier_events():
    graph = _graph()
    _event(graph, sample_events.build(True, run_id="run-905"))
    out = _event(graph, sample_events.tests(3))
    card = out["cards"][0]
    assert _gates(card) == {
        "Change approved": "ok",
        "Main green": "ok",  # from the earlier event, not re-read
        "Regression tests": "fail",
    }
    assert "3 failed" in card.why
    assert out["__interrupt__"][0].value["action"] == "hold_release"
    assert len(next(p for p in card.parts if p.type == "timeline").events) == 2


def test_older_event_does_not_overwrite_newer_news():
    graph = _graph()
    _event(graph, sample_events.build(True, run_id="run-906"))
    stale = sample_events.build(False, run_id="run-904", at=datetime.now(UTC) - timedelta(hours=1))
    out = _event(graph, stale)
    assert _gates(out["cards"][0])["Main green"] == "ok"
    assert "__interrupt__" not in out


def test_deploy_marks_the_release_done():
    graph = _graph()
    _event(graph, sample_events.build(True))
    out = _event(graph, sample_events.deploy())
    card = out["cards"][0]
    assert card.kind == CardKind.live_window and card.title.endswith("released")
    assert card.urgency < 80


def test_ticket_moved_off_approved_is_flagged():
    graph = _graph()
    _event(graph, sample_events.build(True))
    out = _event(graph, sample_events.ticket("on_hold"))
    card = out["cards"][0]
    assert card.title.endswith("change is on_hold")
    assert _gates(card)["Change approved"] == "warn"
