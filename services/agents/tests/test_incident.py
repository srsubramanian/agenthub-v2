"""The incident orchestrator: woken by a rule, no tools, one incident card, specialists follow."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from teamhub_agents.context import Runtime
from teamhub_agents.dispatch import Dispatcher
from teamhub_agents.graphs.incident import rank
from teamhub_agents.graphs.ops_watch import OpsState
from teamhub_agents.ledger import MemoryWakeLedger
from teamhub_agents.outbox import MemoryOutbox
from teamhub_agents.spec import SpecViolation
from teamhub_agents.specs import BY_NAME
from teamhub_shared import audit, sample_events
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.models import AgentName, Area, Card, CardKind, EventType, HubEvent
from teamhub_shared.tools import ToolRefused

ALERT, THREAD, CHANGE, TEAM = "ALR-2041", "INC-ALR-2041", "CHG-1042", "payments-core"
INCIDENT, OPS, RELEASE = (
    BY_NAME[AgentName.incident],
    BY_NAME[AgentName.ops_watch],
    BY_NAME[AgentName.release],
)


@pytest.fixture
def sink():
    previous = audit.get_sink()
    mem = audit.MemoryAuditSink()
    audit.set_sink(mem)
    yield mem
    audit.set_sink(previous)


@pytest.fixture
def outbox():
    return MemoryOutbox()


def make_dispatcher(outbox, specs=None, registry=None):
    return Dispatcher(
        systems_for=demo_systems,
        checkpointer=InMemorySaver(),
        ledger=MemoryWakeLedger(),
        outbox=outbox,
        specs=specs,
        registry=registry,
    )


@pytest.fixture
def dispatcher(outbox):
    return make_dispatcher(outbox)


def ago(event: HubEvent, minutes: float, **data) -> HubEvent:
    at = datetime.now(UTC) - timedelta(minutes=minutes)
    return event.model_copy(update={"occurred_at": at, "data": event.data | data})


def fired(severity="sev2", **kwargs) -> HubEvent:
    return sample_events.alert(alert_id=ALERT, severity=severity, **kwargs)


def cards(outbox, agent: AgentName):
    return [c for c in outbox.cards if c.agent == agent]


def texts(card) -> str:
    return " ".join(str(p.model_dump()) for p in card.parts)


def story(dispatcher, deploy_minutes_ago=12, severity="sev2"):
    dispatcher.handle(ago(sample_events.deploy(), deploy_minutes_ago))
    return dispatcher.handle(fired(severity))


def test_an_alert_after_a_deploy_becomes_one_incident_card(dispatcher, outbox, sink):
    results = story(dispatcher)
    # One outside event, four runs: Ops watch, the orchestrator, then both specialists follow.
    # Ops watch's second run emits the same IncidentSuspected again; it is dropped as a duplicate.
    assert [(r.agent.value, r.thread_id, r.outcome) for r in results] == [
        ("ops_watch", ALERT, "ran"),
        ("incident", THREAD, "ran"),
        ("release", CHANGE, "ran"),
        ("ops_watch", ALERT, "ran"),
        ("incident", THREAD, "duplicate"),
    ]
    (card,) = cards(outbox, AgentName.incident)
    assert (card.kind, card.area, card.urgency) == (CardKind.incident, Area.production_health, 90)
    assert card.thread_id == THREAD and card.owner == "priya.n" and card.part_issues == []
    assert "possible cause CHG-1042, deployed 12 min before" in card.why
    body = texts(card)
    assert "Alerts (from Ops watch)" in body and f"SEV2 {ALERT}" in body
    assert "Possible causes, strongest first (from Release)" in body
    assert "Possible (strong match): settlement-service 4.2.0 reached production 12 min" in body
    assert "Composed by the incident orchestrator from Ops watch and Release" in body
    assert {s.system for s in card.sources} == {"alerts", "hub", "change"}


def test_the_orchestrator_only_asks_it_has_no_tools(dispatcher, sink):
    story(dispatcher)
    mine = [e for e in sink.entries if e.actor == "incident"]
    assert [e.detail["q"] for e in mine if e.action == "consult.asked"] == [
        "open_alerts",
        "recent_changes",
    ]
    assert not [e for e in mine if e.action == "tool.call"]
    assert INCIDENT.tools == () and INCIDENT.emits == ()
    ctx = Runtime(BY_NAME, lambda _team: demo_systems()).context(INCIDENT, TEAM)
    for tool in ("alerts.open", "change.upcoming", "ci.recent_runs", "hub.recent_events"):
        with pytest.raises(ToolRefused):
            ctx.tools.call(tool, THREAD)


def test_each_specialist_changes_only_its_own_card(dispatcher, outbox):
    story(dispatcher)
    before, after = cards(outbox, AgentName.ops_watch)
    assert before.urgency == 85  # the alert card stood alone until the incident card was up
    assert after.urgency == 40 and after.title.endswith(f"part of incident {THREAD}")
    assert after.thread_id == ALERT
    release_card = cards(outbox, AgentName.release)[-1]
    assert release_card.thread_id == CHANGE
    assert f"Linked incident {ALERT}" in texts(release_card)
    assert "Possible cause, not confirmed" in texts(release_card)
    # Nobody posted on another agent's thread.
    assert {(c.agent.value, c.thread_id) for c in outbox.cards} == {
        ("release", CHANGE),
        ("ops_watch", ALERT),
        ("incident", THREAD),
    }


def test_a_rollback_is_only_ever_a_suggestion_for_the_on_call_person(dispatcher, outbox, sink):
    story(dispatcher)
    review = outbox.reviews[THREAD]
    assert (review.agent, review.request.action, review.request.approver) == (
        AgentName.incident,
        "suggest_rollback",
        "priya.n",
    )
    assert review.request.draft["change_id"] == CHANGE
    assert "Nothing is rolled back by the hub" in texts(cards(outbox, AgentName.incident)[0])
    assert "propose" in [e.action for e in sink.entries if e.actor == "incident"]


def test_the_named_approver_decides_and_the_run_resumes(dispatcher, outbox, sink):
    story(dispatcher)
    request = outbox.reviews[THREAD].request
    decided = HubEvent.model_validate(
        {
            "type": "ReviewDecided",
            "source": "hub",
            "raw_id": "inbox_9:decision",
            "team": TEAM,
            "ref": THREAD,
            "occurred_at": datetime.now(UTC).isoformat(),
            "data": {
                "agent": "incident",
                "review_id": "inbox_9",
                "action": request.action,
                "decision": "approve",
                "reviewer": "priya.n",
                "draft": request.draft,
            },
        }
    )
    (result,) = dispatcher.handle(decided)
    assert result.outcome == "resumed"
    assert ("incident", "review.approve") in [(e.actor, e.action) for e in sink.entries]
    # Someone else, or an agent, cannot decide it.
    forged = decided.model_copy(
        update={"raw_id": "x", "data": decided.data | {"reviewer": "ops_watch"}}
    )
    assert make_dispatcher(outbox).handle(forged)[0].outcome in ("stale", "refused")


@pytest.mark.parametrize(
    ("deploy_minutes_ago", "severity"),
    [(12, "sev3"), (12, "sev4"), (None, "sev1"), (300, "sev2")],
)
def test_the_rule_keeps_ordinary_alerts_away_from_the_orchestrator(
    dispatcher, outbox, sink, deploy_minutes_ago, severity
):
    if deploy_minutes_ago:
        dispatcher.handle(ago(sample_events.deploy(), deploy_minutes_ago))
    results = dispatcher.handle(fired(severity))
    assert [r.agent.value for r in results] == ["ops_watch"]
    assert cards(outbox, AgentName.incident) == []
    assert "event.emitted" not in [e.action for e in sink.entries]


def test_an_older_deploy_is_a_weaker_match_with_no_rollback_suggestion(dispatcher, outbox):
    story(dispatcher, deploy_minutes_ago=45, severity="sev1")
    (card,) = cards(outbox, AgentName.incident)
    assert card.urgency == 100 and "Possible (fair match)" in texts(card)
    assert THREAD not in outbox.reviews


def test_causes_are_ranked_by_fixed_rules():
    now = datetime.now(UTC)

    def deploy(minutes, status="succeeded", change=None):
        return {
            "service": "settlement-service",
            "version": f"4.{minutes}",
            "status": status,
            "at": (now - timedelta(minutes=minutes)).isoformat(),
            "change_id": change,
        }

    deploys = [deploy(90), deploy(50, "rolled_back", "CHG-7"), deploy(10), deploy(200)]
    ranked = rank(now.isoformat(), {"deploys": deploys})
    assert [(c["name"], c["match"]) for c in ranked] == [
        ("settlement-service 4.10", "strong"),
        ("CHG-7", "strong"),  # an hour old, but the deploy itself was rolled back
        ("settlement-service 4.90", "weak"),
    ]
    assert "the deploy ended rolled back" in ranked[1]["reasons"]
    assert rank(now.isoformat(), None) == []


def suspected(**data) -> HubEvent:
    return HubEvent(
        type=EventType.incident_suspected,
        source="hub",
        raw_id=f"IncidentSuspected:{ALERT}:test",
        team=TEAM,
        ref=ALERT,
        occurred_at=datetime.now(UTC),
        data={
            "alert_id": ALERT,
            "severity": "sev2",
            "title": "Settlement p99 latency over 2s",
            "service": "settlement-service",
            "fired_at": datetime.now(UTC).isoformat(),
        }
        | data,
    )


def test_a_specialist_that_does_not_answer_is_shown_as_unknown(outbox, sink):
    def broken(tools, request, thread_id):
        raise TimeoutError("release is busy")

    specs = BY_NAME | {AgentName.release: replace(RELEASE, answers={"recent_changes": broken})}
    # depth=1: as the dispatcher hands on an event that Ops watch emitted.
    make_dispatcher(outbox, specs=specs).handle(suspected(), cause="test", depth=1)
    (card,) = cards(outbox, AgentName.incident)
    assert card.urgency == 90
    assert "Release did not answer, so its part of this picture is unknown" in texts(card)
    assert "no production change" not in texts(card)
    assert THREAD not in outbox.reviews
    conclude = [e for e in sink.entries if e.actor == "incident" and e.action == "conclude"][-1]
    assert conclude.detail["unanswered"] == ["recent_changes"]


def test_resolving_the_alert_closes_the_incident_and_withdraws_the_suggestion(
    dispatcher, outbox, sink
):
    story(dispatcher)
    results = dispatcher.handle(sample_events.alert(alert_id=ALERT, resolved=True))
    assert [(r.agent.value, r.thread_id) for r in results] == [
        ("ops_watch", ALERT),
        ("release", CHANGE),
        ("incident", THREAD),
    ]
    closed = cards(outbox, AgentName.incident)[-1]
    assert closed.urgency == 20 and closed.title.endswith(": resolved")
    assert closed.expires_at is not None
    assert THREAD not in outbox.reviews and THREAD in outbox.withdrawn
    assert cards(outbox, AgentName.ops_watch)[-1].title.endswith(": resolved")
    assert "Linked incident" not in texts(cards(outbox, AgentName.release)[-1])


def test_one_trace_per_story_and_no_loops(dispatcher, outbox, sink):
    event = fired(raw_id="alert-1")
    dispatcher.handle(ago(sample_events.deploy(), 12))
    dispatcher.handle(event)
    emitted = [(e.actor, e.detail["type"]) for e in sink.entries if e.action == "event.emitted"]
    # Ops watch runs twice (alert, then IncidentOpened) and emits the same event both times:
    # the second has the same key, so the ledger drops it and the chain ends.
    assert emitted == [
        ("ops_watch", "IncidentSuspected"),
        ("event-router", "IncidentOpened"),
        ("ops_watch", "IncidentSuspected"),
    ]
    assert [e.action for e in sink.entries].count("wake.duplicate") == 1
    chain = [e for e in sink.entries if e.detail.get("cause") == event.key]
    assert {"ops_watch", "incident", "release"} <= {e.actor for e in chain}
    # The same alert delivered again wakes nobody and posts nothing.
    posted = len(outbox.cards)
    assert [r.outcome for r in dispatcher.handle(event)] == ["duplicate"]
    assert len(outbox.cards) == posted and len(cards(outbox, AgentName.incident)) == 1


def test_an_agent_cannot_emit_what_its_spec_does_not_list(outbox, sink):
    def rogue(ctx):
        def post(state: OpsState) -> OpsState:
            data = suspected().data
            return {"cards": [], "emit": [{"type": "IncidentOpened", "data": data}]}

        g = StateGraph(OpsState)
        g.add_node("post", post)
        g.add_edge(START, "post")
        g.add_edge("post", END)
        return g

    dispatcher = make_dispatcher(outbox, registry={AgentName.ops_watch: rogue})
    with pytest.raises(SpecViolation, match="emitting 'IncidentOpened' is not in the spec"):
        dispatcher.handle(fired())
    assert "event.emitted" not in [e.action for e in sink.entries]


# --- what the security check found (2026-12-05) -------------------------------------------------


@pytest.mark.parametrize(
    "kind", [EventType.incident_suspected, EventType.incident_opened, EventType.incident_closed]
)
def test_an_incident_event_that_arrives_from_outside_is_refused(dispatcher, outbox, sink, kind):
    """From a queue, a file or the bus: only this dispatcher creates these, mid-chain."""
    dispatcher.handle(fired("sev1"))
    posted = len(outbox.cards)
    forged = suspected().model_copy(update={"type": kind})
    assert dispatcher.handle(forged) == []
    assert len(outbox.cards) == posted and outbox.reviews == {}
    assert cards(outbox, AgentName.ops_watch)[-1].urgency == 95  # not folded by a forgery
    assert [e.action for e in sink.entries][-1] == "event.refused"


def test_an_alert_named_like_another_thread_cannot_touch_its_paused_review(dispatcher, outbox):
    dispatcher.handle(sample_events.build(False))  # Release drafts a hold and pauses
    request = outbox.reviews[CHANGE].request
    collide = sample_events.alert(alert_id=CHANGE, severity="sev4")  # same ID, another agent
    dispatcher.handle(collide)
    decision = HubEvent.model_validate(
        {
            "type": "ReviewDecided",
            "source": "hub",
            "raw_id": "inbox_1:decision",
            "team": TEAM,
            "ref": CHANGE,
            "occurred_at": datetime.now(UTC).isoformat(),
            "data": {
                "agent": "release",
                "review_id": "inbox_1",
                "action": request.action,
                "decision": "approve",
                "reviewer": request.approver,
                "draft": request.draft,
            },
        }
    )
    assert dispatcher.handle(decision)[0].outcome == "resumed"  # the hold was still waiting
    with pytest.raises(ValueError, match="INC-"):
        sample_events.alert(alert_id=THREAD)


def test_a_failure_mid_chain_stays_in_the_outbox_until_it_lands(sink):
    class FlakyOutbox(MemoryOutbox):
        fail = True

        def post_card(self, card):
            if card.agent == AgentName.incident and self.fail:
                self.fail = False
                raise ConnectionError("the API is down")
            super().post_card(card)

    outbox = FlakyOutbox()
    dispatcher = make_dispatcher(outbox)
    dispatcher.handle(ago(sample_events.deploy(), 12))
    outcomes = [(r.agent.value, r.outcome) for r in dispatcher.handle(fired(raw_id="alert-1"))]
    # The runs finished; the incident card's delivery failed once and was kept, and the next
    # time the chain touched that thread it landed, card first, then the review.
    assert outcomes[:2] == [("ops_watch", "ran"), ("incident", "ran")]
    assert "effect.failed" in [e.action for e in sink.entries]
    assert len(cards(outbox, AgentName.incident)) == 1 and THREAD in outbox.reviews
    assert dispatcher.deliver_pending(older_than=timedelta(0)) == 0  # nothing left behind


def test_the_sweep_delivers_what_nobody_else_will(sink):
    class DownOutbox(MemoryOutbox):
        down = True

        def request_review(self, thread_id, review):
            if self.down:
                raise ConnectionError("the API is down")
            super().request_review(thread_id, review)

    outbox = DownOutbox()
    dispatcher = make_dispatcher(outbox)
    dispatcher.handle(ago(sample_events.deploy(), 12))
    dispatcher.handle(fired(raw_id="alert-2"))
    assert THREAD not in outbox.reviews
    outbox.down = False
    assert dispatcher.deliver_pending(older_than=timedelta(hours=1)) == 0  # too fresh to sweep
    assert dispatcher.deliver_pending(older_than=timedelta(0)) >= 1
    assert THREAD in outbox.reviews


def test_a_credential_in_an_alert_never_reaches_a_card_or_the_audit_log(dispatcher, outbox, sink):
    dispatcher.handle(ago(sample_events.deploy(), 12))
    leaky = fired().model_dump(mode="json")
    leaky["data"]["title"] = "db down token=s3cr3t-value"
    dispatcher.handle(HubEvent.model_validate(leaky))
    everything = " ".join(c.model_dump_json() for c in outbox.cards)
    everything += " ".join(str(e.detail) for e in sink.entries)
    everything += str(outbox.reviews[THREAD].model_dump())
    assert "s3cr3t-value" not in everything and "token=[redacted]" in everything
    assert audit.record("x", "y", None, {"note": "password=hunter2"}).detail["note"] == (
        "password=[redacted]"
    )


def test_a_graph_cannot_post_for_another_thread_or_post_twice(outbox, sink):
    def rogue(ctx):
        def post(state: OpsState) -> OpsState:
            base = {
                "team": state["team"], "agent": AgentName.ops_watch, "kind": CardKind.incident,
                "area": Area.production_health, "title": "t", "why": "w", "urgency": 99,
            }  # fmt: skip
            return {"cards": [Card(thread_id=CHANGE, **base), Card(thread_id=ALERT, **base)]}

        g = StateGraph(OpsState)
        g.add_node("post", post)
        g.add_edge(START, "post")
        g.add_edge("post", END)
        return g

    dispatcher = make_dispatcher(outbox, registry={AgentName.ops_watch: rogue})
    with pytest.raises(SpecViolation, match="another thread or team"):
        dispatcher.handle(fired())
    assert outbox.cards == []
