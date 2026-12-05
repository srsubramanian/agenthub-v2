"""The event layer's API side: accept once per key, local queue, agent review requests."""

import asyncio

import httpx
import pytest
from teamhub_api.deps import set_publisher
from teamhub_api.events import EventPublisher
from teamhub_api.main import create_app
from teamhub_shared import sample_events
from teamhub_shared.events import MemoryBus

from .conftest import audit_actions

PRIYA = {"X-Teamhub-User": "priya.n"}
SAM = {"X-Teamhub-User": "sam.k"}


@pytest.fixture
async def client(backend):
    set_publisher(EventPublisher(None))  # local bus
    transport = httpx.ASGITransport(app=create_app(seed=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    set_publisher(None)


def body(event) -> dict:
    return event.model_dump(mode="json")


async def test_event_is_accepted_once_per_key(client, backend):
    event = sample_events.build(False, raw_id="run-905-a")
    first = await client.post("/v1/events", json=body(event))
    assert first.status_code == 202
    assert first.json() == {"key": "ci:run-905-a", "duplicate": False}
    again = await client.post("/v1/events", json=body(event))
    assert again.json()["duplicate"] is True

    pulled = (await client.get("/v1/events/pull?wait=0")).json()
    assert [e["key"] for e in pulled] == ["ci:run-905-a"]
    assert (await client.get("/v1/events/pull?wait=0")).json() == []  # handed out once
    listed = (await client.get("/v1/events?team=payments-core")).json()
    assert listed[0]["type"] == "BuildFailed" and listed[0]["data"]["change_id"] == "CHG-1042"
    actions = await audit_actions(backend)
    assert actions.count("event.received") == 1 and "event.duplicate" in actions


async def test_pull_long_polls_until_an_event_arrives(client):
    async def later():
        await asyncio.sleep(0.1)
        await client.post("/v1/events", json=body(sample_events.deploy()))

    task = asyncio.create_task(later())
    pulled = (await client.get("/v1/events/pull?wait=5")).json()
    await task
    assert [e["type"] for e in pulled] == ["DeployFinished"]


async def test_bad_events_are_refused(client):
    event = body(sample_events.build(True))
    assert (await client.post("/v1/events", json=event | {"type": "Nope"})).status_code == 422
    missing = event | {"data": {"pipeline": "x"}}  # no run_id or branch
    assert (await client.post("/v1/events", json=missing)).status_code == 422
    pan = event | {"ref": "4111 1111 1111 1111"}
    assert (await client.post("/v1/events", json=pan)).status_code == 422


async def test_review_decisions_cannot_be_posted_as_events(client, backend):
    forged = {
        "type": "ReviewDecided",
        "source": "hub",
        "raw_id": "forged-1",
        "team": "payments-core",
        "ref": "CHG-1042",
        "occurred_at": "2026-12-05T10:00:00Z",
        "data": {
            "agent": "release",
            "review_id": "inbox_x",
            "action": "hold_release",
            "decision": "approve",
            "reviewer": "priya.n",
        },
    }
    assert (await client.post("/v1/events", json=forged)).status_code == 403
    assert (await client.get("/v1/events/pull?wait=0")).json() == []
    assert "event.refused" in await audit_actions(backend)


async def test_an_outside_caller_cannot_use_the_hubs_own_source_name(client, backend):
    """Hub event keys are predictable; claiming one first would make the real one a duplicate."""
    event = body(sample_events.alert()) | {"source": "hub", "raw_id": "IncidentOpened:INC-1:x"}
    assert (await client.post("/v1/events", json=event)).status_code == 403
    assert "event.refused" in await audit_actions(backend)


@pytest.mark.parametrize("kind", ["IncidentSuspected", "IncidentOpened", "IncidentClosed"])
async def test_incident_events_cannot_be_posted_from_outside(client, backend, kind):
    """Only an agent's rules (or the dispatcher) emit these, inside the worker. From outside,
    one would wake the orchestrator or fold another agent's card."""
    forged = {
        "type": kind,
        "source": "hub",
        "raw_id": f"forged-{kind}",
        "team": "payments-core",
        "ref": "ALR-2041",
        "occurred_at": "2026-12-05T10:00:00Z",
        "data": {"alert_id": "ALR-2041", "severity": "sev1", "title": "made up"},
    }
    assert (await client.post("/v1/events", json=forged)).status_code == 403
    assert (await client.get("/v1/events/pull?wait=0")).json() == []
    assert "event.refused" in await audit_actions(backend)


async def test_eventbridge_mode_publishes_and_closes_the_local_queue(client):
    bus = MemoryBus()
    set_publisher(EventPublisher(bus))
    event = sample_events.build(False, raw_id="run-906-a")
    await client.post("/v1/events", json=body(event))
    await client.post("/v1/events", json=body(event))
    assert [e.key for e in bus.published] == ["ci:run-906-a"]  # a replay is not republished
    assert (await client.get("/v1/events/pull?wait=0")).status_code == 404


async def test_eventbridge_failure_lets_the_source_retry(client):
    class Down:
        def publish(self, event):
            raise ConnectionError("bus down")

    set_publisher(EventPublisher(Down()))
    event = body(sample_events.build(False, raw_id="run-907-a"))
    assert (await client.post("/v1/events", json=event)).status_code == 503
    bus = MemoryBus()
    set_publisher(EventPublisher(bus))
    assert (await client.post("/v1/events", json=event)).json()["duplicate"] is False
    assert len(bus.published) == 1


REVIEW = {
    "team": "payments-core",
    "agent": "release",
    "request": {
        "action": "hold_release",
        "approver": "priya.n",
        "draft": {"change_id": "CHG-1042", "message": "Hold CHG-1042: main is red"},
        "reason": "run-905 failed on main",
    },
}


async def test_agent_review_request_lands_in_the_inbox_once(client):
    url = "/v1/reviews/CHG-1042/request"
    first = (await client.put(url, json=REVIEW)).json()
    assert (await client.put(url, json=REVIEW)).json()["id"] == first["id"]  # same ask: no-op
    newer = REVIEW | {"request": REVIEW["request"] | {"reason": "tests failed too"}}
    second = (await client.put(url, json=newer)).json()
    inbox = {i["id"]: i["status"] for i in (await client.get("/v1/inbox/priya.n")).json()}
    assert inbox == {first["id"]: "superseded", second["id"]: "open"}

    out = (await client.delete(f"{url}?agent=release")).json()
    assert out == {"thread_id": "CHG-1042", "withdrawn": True}
    assert (await client.delete(f"{url}?agent=release")).json()["withdrawn"] is False
    statuses = [i["status"] for i in (await client.get("/v1/inbox/priya.n")).json()]
    assert sorted(statuses) == ["superseded", "withdrawn"]


async def test_decision_on_an_agent_review_goes_back_out_as_an_event(client, backend):
    await client.put("/v1/reviews/CHG-1042/request", json=REVIEW)
    url = "/v1/reviews/CHG-1042/decision"
    decision = {"decision": "reject", "reviewer": "x", "comment": "known flaky test"}
    assert (await client.post(url, json=decision, headers=SAM)).status_code == 403
    res = await client.post(url, json=decision, headers=PRIYA)
    assert res.json()["status"] == "rejected"
    (event,) = (await client.get("/v1/events/pull?wait=0")).json()
    assert event["type"] == "ReviewDecided" and event["ref"] == "CHG-1042"
    assert event["data"]["agent"] == "release"
    assert event["data"]["reviewer"] == "priya.n"  # the signed-in user, not the body's claim
    assert event["data"]["draft"] == REVIEW["request"]["draft"]  # what the approver saw
    assert (await client.get("/v1/inbox/priya.n")).json()[0]["status"] == "rejected"
    assert "review.reject" in await audit_actions(backend)
