"""The agent contract: specs are well formed, and the dispatcher holds agents to them."""

from dataclasses import replace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from teamhub_agents import worker
from teamhub_agents.context import context_for
from teamhub_agents.dispatch import Dispatcher
from teamhub_agents.graphs.release import ReleaseState
from teamhub_agents.ledger import MemoryWakeLedger
from teamhub_agents.outbox import MemoryOutbox
from teamhub_agents.registry import REGISTRY
from teamhub_agents.routing import ROUTES
from teamhub_agents.spec import (
    AgentSpec,
    ReviewRule,
    SpecViolation,
    check_specs,
    review_problem,
)
from teamhub_agents.specs import BY_NAME, SPECS
from teamhub_agents.triggers import SCHEDULES
from teamhub_shared import audit, sample_events
from teamhub_shared.connectors.demo_mcp import demo_mcp_connections
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.mcp_source import McpServers
from teamhub_shared.models import AgentName, Area, Card, CardKind, EventType, ReviewRequest, Source
from teamhub_shared.tools import CATALOG, ToolRefused

RELEASE = BY_NAME[AgentName.release]


@pytest.fixture
def sink():
    previous = audit.get_sink()
    mem = audit.MemoryAuditSink()
    audit.set_sink(mem)
    yield mem
    audit.set_sink(previous)


def test_the_real_specs_keep_the_contract():
    assert check_specs(SPECS) == []


def test_registry_routes_and_schedules_come_from_the_specs():
    # Quality is off: it has no graph yet.
    assert set(REGISTRY) == {
        AgentName.briefing,
        AgentName.release,
        AgentName.ops_watch,
        AgentName.incident,
    }
    assert {r.name for r in ROUTES} == {
        "release.change-signals",
        "quality.unlinked-runs",
        "ops_watch.alerts",
        "incident.suspected",
        "review.decided",
    }
    assert sorted((t.agent, t.spec) for t in SCHEDULES) == [
        (AgentName.briefing, "cron(0 17 ? * MON-FRI *)"),
        (AgentName.briefing, "cron(0 8 ? * MON-FRI *)"),
        (AgentName.release, "rate(1 hour)"),
    ]


def _orchestrator(**changes) -> AgentSpec:
    base = AgentSpec(
        name=AgentName.knowledge, kind="orchestrator", version="0.1.0", status="off",
        thread_kind="incident",
    )  # fmt: skip
    return replace(base, **changes)


@pytest.mark.parametrize(
    ("specs", "expected"),
    [
        ([replace(RELEASE, owner="briefing")], "owner is an agent"),
        ([replace(RELEASE, version="v2")], "not MAJOR.MINOR.PATCH"),
        ([_orchestrator(tools=("ci.recent_runs",))], "an orchestrator has no tools"),
        ([_orchestrator(emits=(EventType.incident_closed,))], "an orchestrator emits no events"),
        ([replace(RELEASE, emits=(EventType.alert_fired,))], "may not emit AlertFired"),
        ([replace(RELEASE, emits=(EventType.review_decided,))], "may not emit ReviewDecided"),
        (
            [replace(RELEASE, investigate=True, investigate_tools=("alerts.open",))],
            "subset of tools",
        ),
        ([replace(RELEASE, investigate_tools=("ci.recent_runs",))], "investigate is off"),
        ([replace(RELEASE, tools=("scm.merge_pull_request",))], "is not in the catalog"),
        ([replace(RELEASE, asks=("test_health",))], "is not in the question catalog"),
        ([BY_NAME[AgentName.ops_watch]], "asks 'recent_changes', which no agent answers"),
        ([replace(RELEASE, answers={"test_health": print})], "is not in the question catalog"),
        (
            [replace(BY_NAME[AgentName.ops_watch], answers=RELEASE.answers)],
            "answers 'recent_changes', which belongs to release",
        ),
        ([replace(RELEASE, routes=BY_NAME[AgentName.quality].routes)], "wakes another agent"),
        ([replace(RELEASE, reviews=(ReviewRule("hold_release", "release"),))], "agent as approver"),
        (
            [replace(RELEASE, reviews=(ReviewRule("delete_branch", "someone"),))],
            "review 'delete_branch' has no approver route",
        ),
        (
            [RELEASE, _orchestrator(thread_kind="change", reviews=RELEASE.reviews)],
            "release already drafts 'hold_release' on change threads",
        ),
        ([replace(RELEASE, build=None)], "no graph builder"),
        ([replace(RELEASE, prompt="missing.md")], "prompt file 'missing.md' is missing"),
        ([replace(RELEASE, eval=None)], "eval file None is missing"),
        ([replace(RELEASE, card_kinds=())], "lists no card kinds"),
        ([RELEASE, RELEASE], "more than one spec"),
    ],
)
def test_check_specs_names_each_broken_rule(specs, expected):
    assert any(expected in p for p in check_specs(specs)), check_specs(specs)


def test_a_review_for_an_agent_or_an_unlisted_action_is_refused():
    ok = ReviewRequest(
        action="hold_release",
        approver="dana.k",
        approver_role="release_manager",
        draft={},
        reason="red build",
    )
    assert review_problem(RELEASE, ok) is None
    for role in (None, "on_call_lead"):  # a hold goes to the release manager and nobody else
        wrong = ok.model_copy(update={"approver_role": role})
        assert "must go to the release_manager" in review_problem(RELEASE, wrong)
    rollback = ok.model_copy(update={"action": "rollback"})
    assert "not in the spec" in review_problem(RELEASE, rollback)
    assert "agent" in review_problem(RELEASE, ok.model_copy(update={"approver": "ops_watch"}))


def _rogue_release(kind: CardKind, area: Area):
    """A release graph that posts whatever card it is told to."""

    def build(ctx):
        def post(state: ReleaseState) -> ReleaseState:
            card = Card(
                team=state["team"], agent=AgentName.release, thread_id=state["thread_id"],
                kind=kind, area=area, title="t", why="w", urgency=50,
                sources=[Source(system="ci", ref="run-1")],
            )  # fmt: skip
            return {"cards": [card]}

        g = StateGraph(ReleaseState)
        g.add_node("post", post)
        g.add_edge(START, "post")
        g.add_edge("post", END)
        return g

    return build


@pytest.mark.parametrize(
    ("kind", "area", "why"),
    [
        (CardKind.incident, Area.changes, "card kind 'incident' is not in the spec"),
        (CardKind.go_no_go, Area.security, "area 'security' is not in the spec"),
    ],
)
def test_dispatcher_posts_nothing_outside_the_spec(sink, kind, area, why):
    outbox = MemoryOutbox()
    dispatcher = Dispatcher(
        systems_for=demo_systems,
        checkpointer=InMemorySaver(),
        ledger=MemoryWakeLedger(),
        outbox=outbox,
        registry={AgentName.release: _rogue_release(kind, area)},
    )
    with pytest.raises(SpecViolation, match="release"):
        dispatcher.handle(sample_events.build(False))
    assert outbox.cards == []
    refused = [e for e in sink.entries if e.action == "spec.refused"]
    assert refused and why in refused[0].detail["why"][0]
    assert "wake.failed" in [e.action for e in sink.entries]


def test_every_record_of_a_wake_carries_the_version_and_the_cause(sink):
    dispatcher = Dispatcher(
        systems_for=demo_systems,
        checkpointer=InMemorySaver(),
        ledger=MemoryWakeLedger(),
        outbox=MemoryOutbox(),
    )
    event = sample_events.build(False)
    dispatcher.handle(event)
    by_agent = [e for e in sink.entries if e.actor == AgentName.release]
    assert {"trigger.received", "read", "conclude", "propose"} <= {e.action for e in by_agent}
    for entry in by_agent:
        assert entry.detail["agent_version"] == RELEASE.version, entry.action
        assert entry.detail["cause"] == event.key, entry.action


def test_worker_records_what_each_agent_may_do_and_refuses_a_broken_contract(sink, monkeypatch):
    worker.load_specs()
    loaded = {e.detail["agent"]: e.detail for e in sink.entries if e.action == "spec.loaded"}
    assert set(loaded) == {s.name.value for s in SPECS}
    assert loaded["release"]["digest"] == RELEASE.digest()
    assert loaded["release"]["permissions"]["reviews"] == ["hold_release"]
    # Widening a permission changes the digest, so it shows in the audit log.
    wider = replace(RELEASE, card_kinds=(*RELEASE.card_kinds, CardKind.incident))
    assert wider.digest() != RELEASE.digest()

    monkeypatch.setattr(worker, "SPECS", (replace(RELEASE, owner="briefing"),))
    with pytest.raises(SystemExit, match="owner is an agent"):
        worker.load_specs()


def test_a_spec_may_not_list_a_tool_that_writes():
    writing = CATALOG | {"ci.recent_runs": replace(CATALOG["ci.recent_runs"], read_only=False)}
    assert "release: tool 'ci.recent_runs' is not read-only" in check_specs(SPECS, writing)


def test_an_agent_reads_only_what_its_spec_lists(sink):
    """Take a tool off Release's allowlist: its graph can no longer read that system."""
    narrowed = replace(RELEASE, tools=("change.upcoming",))
    graph = RELEASE.build(context_for(narrowed, demo_systems())).compile()
    with pytest.raises(ToolRefused, match=r"ci\.recent_runs"):
        graph.invoke({"team": "payments-core", "thread_id": "CHG-1042"})
    assert "tool.refused" in [e.action for e in sink.entries]


def test_an_mcp_tool_in_the_catalog_needs_a_pin_and_must_be_read_only():
    spec = CATALOG["scm.get_pull_request"]
    unpinned = replace(spec, mcp=replace(spec.mcp, pin=""))
    assert check_specs(SPECS, catalog=CATALOG | {spec.name: unpinned}) == [
        "catalog: scm.get_pull_request maps an MCP tool without a pin"
    ]
    writes = replace(spec, read_only=False)
    assert check_specs(SPECS, catalog=CATALOG | {spec.name: writes}) == [
        "catalog: scm.get_pull_request maps an MCP tool that is not read-only"
    ]


def test_an_agent_reads_an_mcp_tool_only_when_its_spec_lists_it():
    servers = McpServers(demo_mcp_connections())
    ops = context_for(BY_NAME[AgentName.ops_watch], demo_systems(), mcp=servers)
    with pytest.raises(ToolRefused):
        ops.tools.call("scm.list_pull_requests")
    release = context_for(BY_NAME[AgentName.release], demo_systems(), mcp=servers)
    result = release.tools.call("scm.list_pull_requests")
    assert [p.id for p in result.items] == ["PR-412", "PR-415"]


def test_investigate_needs_something_to_look_at():
    ops = BY_NAME[AgentName.ops_watch]
    empty = replace(ops, investigate_tools=())
    assert check_specs([empty if s.name == ops.name else s for s in SPECS]) == [
        "ops_watch: investigate is on with nothing to look at"
    ]
