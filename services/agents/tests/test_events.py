"""Event layer, worker side: routing, idempotent wakes, audit, review loop."""

import json
import os
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from teamhub_agents.dispatch import Dispatcher
from teamhub_agents.ledger import MemoryWakeLedger
from teamhub_agents.outbox import MemoryOutbox
from teamhub_agents.routing import ROUTES, event_patterns, route
from teamhub_agents.triggers import TRIGGERS
from teamhub_shared import audit, sample_events
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.events import EVENT_SOURCE, eventbridge_entry, from_eventbridge
from teamhub_shared.models import AgentName, EventType, HubEvent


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


@pytest.fixture
def dispatcher(outbox):
    return Dispatcher(
        systems_for=demo_systems,
        checkpointer=InMemorySaver(),
        ledger=MemoryWakeLedger(),
        outbox=outbox,
    )


def actions(sink) -> list[str]:
    return [e.action for e in sink.entries]


def decided(
    decision: str,
    raw_id: str = "inbox_1:decision",
    *,
    draft: dict | None = None,
    reviewer: str = "dana.k",  # the release manager (tests/conftest.py)
    source: str = "hub",
) -> HubEvent:
    return HubEvent.model_validate(
        {
            "type": "ReviewDecided",
            "source": source,
            "raw_id": raw_id,
            "team": "payments-core",
            "ref": "CHG-1042",
            "occurred_at": "2026-12-05T10:00:00Z",
            "data": {
                "agent": "release",
                "review_id": "inbox_1",
                "action": "hold_release",
                "decision": decision,
                "reviewer": reviewer,
                "draft": draft,
            },
        }
    )


def test_routes_pick_agent_and_meaningful_thread():
    assert [(w.agent, w.thread_id) for w in route(sample_events.build(False))] == [
        (AgentName.release, "CHG-1042")
    ]
    unlinked = sample_events.build(False, change=None, run_id="run-950")
    assert [(w.agent, w.thread_id) for w in route(unlinked)] == [(AgentName.quality, "run-950")]
    alert = sample_events.alert()
    assert route(alert)[0].agent == AgentName.ops_watch
    assert route(alert)[0].thread_id == alert.data["alert_id"]
    assert route(decided("approve"))[0].agent == AgentName.release


def test_every_event_type_has_a_route_and_a_rule():
    routed = {t for r in ROUTES for t in r.types}
    assert routed == set(EventType)
    patterns = event_patterns()
    assert patterns["release.change-signals"]["source"] == [EVENT_SOURCE]
    assert "BuildFailed" in patterns["release.change-signals"]["detail-type"]
    assert any(t.kind == "event" and t.spec == "BuildFailed" for t in TRIGGERS)


def test_eventbridge_envelope_round_trips():
    event = sample_events.build(False)
    entry = eventbridge_entry(event, "teamhub")
    assert entry["Source"] == EVENT_SOURCE and entry["DetailType"] == "BuildFailed"
    envelope = {
        "source": entry["Source"],
        "detail-type": entry["DetailType"],
        "detail": json.loads(entry["Detail"]),
    }
    assert from_eventbridge(envelope).key == event.key


def test_build_failed_updates_card_and_drafts_a_hold(dispatcher, outbox, sink):
    event = sample_events.build(False, run_id="run-905")
    (result,) = dispatcher.handle(event)
    assert result.outcome == "ran" and result.review
    card = outbox.cards[-1]
    assert card.thread_id == "CHG-1042" and card.urgency >= 80
    assert "run-905" in card.why
    review = outbox.reviews["CHG-1042"]
    assert review.request.action == "hold_release" and review.request.approver == "dana.k"
    assert ["trigger.received", "read", "conclude", "propose"] == [
        a for a in actions(sink) if a in {"trigger.received", "read", "conclude", "propose"}
    ]
    wake = next(e for e in sink.entries if e.action == "trigger.received")
    assert (
        wake.detail["event"]
        == "ci:"
        + sample_events.build(False, raw_id="x").raw_id[:0]
        + (wake.detail["event"].split(":", 1)[1])
    )
    assert wake.thread_id == "CHG-1042" and wake.actor == "release"


def test_replayed_event_wakes_nobody_twice(dispatcher, outbox, sink):
    event = sample_events.build(False, raw_id="run-905-replay")
    dispatcher.handle(event)
    (again,) = dispatcher.handle(event)
    assert again.outcome == "duplicate"
    assert len(outbox.cards) == 1
    assert actions(sink).count("trigger.received") == 1
    assert "wake.duplicate" in actions(sink)


def test_fix_withdraws_the_hold(dispatcher, outbox):
    dispatcher.handle(sample_events.build(False))
    assert "CHG-1042" in outbox.reviews
    dispatcher.handle(sample_events.build(True))
    assert outbox.cards[-1].title.endswith("on track")
    assert outbox.withdrawn == ["CHG-1042"]


def test_decision_resumes_the_paused_run(dispatcher, outbox, sink):
    dispatcher.handle(sample_events.build(False))
    draft = outbox.reviews["CHG-1042"].request.draft
    (result,) = dispatcher.handle(decided("reject", draft=draft))
    assert result.outcome == "resumed"
    assert "review.reject" in actions(sink)
    (stale,) = dispatcher.handle(decided("approve", raw_id="inbox_1:again", draft=draft))
    assert stale.outcome == "stale"  # nothing paused any more


def test_only_the_hubs_decision_by_the_named_approver_on_this_draft_resumes(
    dispatcher, outbox, sink
):
    dispatcher.handle(sample_events.build(False))
    draft = outbox.reviews["CHG-1042"].request.draft
    forged = [
        decided("approve", "f1", draft=draft, source="ci"),  # not from the hub's inbox
        decided("approve", "f2", draft=draft, reviewer="mallory"),  # not the named approver
        decided("approve", "f3", draft={"change_id": "CHG-1042", "message": "an older draft"}),
        decided("approve", "f4"),  # no draft at all
    ]
    for event in forged:
        (result,) = dispatcher.handle(event)
        assert result.outcome == "refused"
    assert actions(sink).count("review.refused") == 4
    assert "review.approve" not in actions(sink)
    (real,) = dispatcher.handle(decided("approve", "real", draft=draft))
    assert real.outcome == "resumed"  # the run was still paused, untouched by the forgeries


def test_agents_not_enabled_are_skipped_and_audited(dispatcher, outbox, sink):
    unlinked = sample_events.build(False, change=None, run_id="run-950")  # Quality has no graph
    (result,) = dispatcher.handle(unlinked)
    assert result.outcome == "skipped"
    assert outbox.cards == []
    assert "wake.skipped" in actions(sink)


def test_failed_wake_can_be_retried(outbox, sink):
    calls = {"n": 0}

    def flaky(team):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("CI down")
        return demo_systems(team)

    d = Dispatcher(
        systems_for=flaky, checkpointer=InMemorySaver(), ledger=MemoryWakeLedger(), outbox=outbox
    )
    event = sample_events.build(False, raw_id="run-910")
    with pytest.raises(ConnectionError):
        d.handle(event)
    assert "wake.failed" in actions(sink)
    (retry,) = d.handle(event)
    assert retry.outcome == "ran"


TEST_DB = os.environ.get("TEAMHUB_TEST_DATABASE_URL")


@pytest.mark.skipif(not TEST_DB, reason="set TEAMHUB_TEST_DATABASE_URL to a migrated scratch DB")
def test_postgres_ledger_claims_once_and_allows_retry_after_failure():
    from teamhub_agents.ledger import PostgresWakeLedger

    ledger = PostgresWakeLedger(TEST_DB)
    key = f"ci:{uuid4().hex}"
    assert ledger.claim(key, "release", "CHG-1042") is True
    assert ledger.claim(key, "release", "CHG-1042") is False  # running elsewhere
    ledger.finish(key, "release", "failed", "boom")
    assert ledger.claim(key, "release", "CHG-1042") is True
    ledger.finish(key, "release", "done")
    assert ledger.claim(key, "release", "CHG-1042") is False


def test_worker_handles_one_event_from_a_file(tmp_path, capsys):
    from teamhub_agents import worker

    path = tmp_path / "event.json"
    path.write_text(json.dumps(sample_events.build(False).model_dump(mode="json")))
    assert worker.main(["--event", str(path)]) == 0
    (result,) = json.loads(capsys.readouterr().out)
    assert result["agent"] == "release" and result["outcome"] == "ran"
