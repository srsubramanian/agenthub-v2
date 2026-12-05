"""Event layer, worker side: routing, idempotent wakes, audit, review loop."""

import json
import os
from datetime import timedelta
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from teamhub_agents.dispatch import Dispatcher
from teamhub_agents.effects import Effect, MemoryEffectLog
from teamhub_agents.leases import MemoryLeases, ThreadBusy, lease_key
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


def test_a_thread_runs_one_wake_at_a_time(outbox, sink):
    leases = MemoryLeases()
    d = Dispatcher(
        systems_for=demo_systems,
        checkpointer=InMemorySaver(),
        ledger=MemoryWakeLedger(),
        outbox=outbox,
        leases=leases,
        thread_wait=0.05,
    )
    event = sample_events.build(False, raw_id="run-920")
    # Another worker is running the Release agent on CHG-1042.
    assert leases.acquire(lease_key("payments-core", "release", "CHG-1042"), 0)
    with pytest.raises(ThreadBusy):
        d.handle(event)
    assert "wake.busy" in actions(sink) and outbox.cards == []
    leases.release(lease_key("payments-core", "release", "CHG-1042"))
    (retry,) = d.handle(event)  # the queue redelivers it
    assert retry.outcome == "ran" and len(outbox.cards) == 1


def test_other_threads_and_agents_do_not_wait(outbox):
    leases = MemoryLeases()
    d = Dispatcher(
        systems_for=demo_systems,
        checkpointer=InMemorySaver(),
        ledger=MemoryWakeLedger(),
        outbox=outbox,
        leases=leases,
        thread_wait=0.05,
    )
    assert leases.acquire(lease_key("payments-core", "release", "CHG-9999"), 0)
    assert leases.acquire(lease_key("payments-core", "ops_watch", "CHG-1042"), 0)
    (result,) = d.handle(sample_events.build(False, raw_id="run-921"))
    assert result.outcome == "ran"


class DiesAfterTheRun(MemoryOutbox):
    """A worker that stops between finishing a run and posting its results."""

    dead = True

    def post_card(self, card):
        if self.dead:
            raise SystemExit("worker stopped")
        super().post_card(card)


def test_a_run_lost_before_delivery_lands_before_the_next_one(sink):
    effects, outbox = MemoryEffectLog(), DiesAfterTheRun()
    first = Dispatcher(
        systems_for=demo_systems,
        checkpointer=InMemorySaver(),
        ledger=MemoryWakeLedger(),
        outbox=outbox,
        effects=effects,
    )
    with pytest.raises(SystemExit):
        first.handle(sample_events.build(False, raw_id="run-930"))
    assert outbox.cards == [] and [e.kind for e in effects.pending()] == [
        "card",
        "review_request",
    ]
    # A second worker (same database) takes the next event on that thread.
    outbox.dead = False
    second = Dispatcher(
        systems_for=demo_systems,
        checkpointer=first.checkpointer,
        ledger=first.ledger,
        outbox=outbox,
        effects=effects,
    )
    second.handle(sample_events.build(True, raw_id="run-931"))
    # The lost run's red card and hold land first, then the fix supersedes them.
    titles = [c.title for c in outbox.cards]
    assert len(titles) == 2 and not titles[0].endswith("on track")
    assert titles[1].endswith("on track")
    assert "CHG-1042" not in outbox.reviews and outbox.withdrawn == ["CHG-1042"]
    assert effects.pending() == []


def test_a_wake_keeps_its_first_recorded_results():
    log = MemoryEffectLog()
    one = Effect("card", "payments-core", "CHG-1042", {"n": 1})
    two = Effect("card", "payments-core", "CHG-1042", {"n": 2})
    assert log.record("ci:run-1", "release", [one]) is True
    assert log.record("ci:run-1", "release", [two]) is False
    assert [e.payload for e in log.pending()] == [{"n": 1}]
    assert log.pending(older_than=timedelta(hours=1)) == []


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


@pytest.mark.skipif(not TEST_DB, reason="set TEAMHUB_TEST_DATABASE_URL to a migrated scratch DB")
def test_postgres_outbox_and_leases():
    from teamhub_agents.effects import PostgresEffectLog
    from teamhub_agents.leases import PostgresLeases

    log, key = PostgresEffectLog(TEST_DB), f"ci:{uuid4().hex}"
    effects = [Effect("card", "payments-core", key, {"n": 1}), Effect("event", "t", key, {})]
    assert log.record(key, "release", effects) is True
    assert log.record(key, "release", effects) is False
    pending = log.pending(event_key=key)
    assert [e.kind for e in pending] == ["card", "event"]
    log.delivered(pending[0])
    assert log.failed(pending[1], "boom") == 1
    assert [e.kind for e in log.pending(event_key=key)] == ["event"]

    a, b = PostgresLeases(TEST_DB), PostgresLeases(TEST_DB)
    assert a.acquire(key, 0) is True
    assert b.acquire(key, 0.3) is False  # another worker holds it
    a.release(key)
    assert b.acquire(key, 0) is True
    b.conn.close()  # a worker that dies lets go
    assert a.acquire(key, 0) is True


def test_sqs_puts_a_busy_threads_event_back_soon_and_deletes_handled_ones():
    from teamhub_agents.sources import SqsSource
    from teamhub_shared.events import eventbridge_entry

    class FakeSqs:
        def __init__(self, bodies):
            self.bodies, self.calls = bodies, []

        def receive_message(self, **_):
            return {
                "Messages": [
                    {"Body": b, "ReceiptHandle": f"rh-{i}", "MessageId": str(i)}
                    for i, b in enumerate(self.bodies)
                ]
            }

        def delete_message(self, **kw):
            self.calls.append(("delete", kw["ReceiptHandle"]))

        def change_message_visibility(self, **kw):
            self.calls.append(("later", kw["ReceiptHandle"], kw["VisibilityTimeout"]))

    def envelope(raw_id):
        entry = eventbridge_entry(sample_events.build(False, raw_id=raw_id), "teamhub")
        return json.dumps(
            {
                "source": entry["Source"],
                "detail-type": entry["DetailType"],
                "detail": json.loads(entry["Detail"]),
            }
        )

    def handle(event):
        if event.raw_id == "busy":
            raise ThreadBusy("payments-core:release:CHG-1042")

    sqs = FakeSqs([envelope("busy"), envelope("fine")])
    SqsSource("q", "us-east-1", client=sqs).poll(handle)
    assert sqs.calls == [("later", "rh-0", SqsSource.BUSY_RETRY), ("delete", "rh-1")]
