"""The hub side of the runner: hello with versions, pinned requests, ack and result to a card."""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from teamhub_api.main import create_app
from teamhub_api.runner_hub import get_runner_hub, set_skill_registry
from teamhub_api.store import get_store
from teamhub_shared import audit
from teamhub_shared.config import Settings, get_settings
from teamhub_shared.models import RunnerHello, RunOutcome
from teamhub_shared.runner import DEFAULT_DIR, SkillRegistry

USER = {"X-Teamhub-User": "priya.n"}
ASK = {"team": "payments-core", "skill": "repo-status", "inputs": {"repo": "agenthub-v2"}}
REGISTRY = SkillRegistry.load(DEFAULT_DIR)


@pytest.fixture(autouse=True)
def _clean():
    get_store().clear()
    get_runner_hub().clear()
    set_skill_registry(REGISTRY)
    yield
    set_skill_registry(None)


def client(settings: Settings | None = None) -> TestClient:
    app = create_app(seed=False)
    app.dependency_overrides[get_settings] = lambda: settings or Settings(env="local")
    return TestClient(app)


def hello(versions=("1.0.0", "1.1.0"), owner="priya.n") -> dict:
    skills = [REGISTRY.bundles[f"repo-status@{v}"].ref for v in versions]
    body = RunnerHello(runner="my-laptop", owner=owner, version="0.1.0", skills=skills)
    return {"type": "hello", "payload": body.model_dump(mode="json")}


def card(tc: TestClient, card_id: str) -> dict:
    return next(c for c in tc.get("/v1/cards").json() if c["id"] == card_id)


def sync(ws) -> None:
    """Wait until the hub has handled everything sent so far (it answers a bad message in order)."""
    ws.send_json({"type": "result", "payload": {}})
    assert ws.receive_json()["type"] == "error"


def actions() -> list[str]:
    return [e.action for e in audit.get_sink().entries]


def test_full_round_trip_pins_the_default_version_and_posts_a_card():
    with client() as tc, tc.websocket_connect("/v1/runner/ws") as ws:
        ws.send_json(hello())
        assert ws.receive_json()["type"] == "hello"
        assert tc.get("/v1/runner/runners").json()[0]["runner"] == "my-laptop"

        r = tc.post("/v1/runner/requests", json=ASK, headers=USER)
        assert r.status_code == 201, r.text
        req = r.json()
        assert req["skill"]["version"] == "1.1.0"  # the registry default
        assert req["skill"]["digest"] == REGISTRY.bundles["repo-status@1.1.0"].digest
        sent = ws.receive_json()
        assert sent["type"] == "request" and sent["payload"]["id"] == req["id"]

        assert card(tc, req["card_id"])["title"].startswith("Waiting for you to confirm")

        ws.send_json({"type": "ack", "payload": {"request_id": req["id"], "decision": "confirmed"}})
        out = RunOutcome(
            request_id=req["id"],
            skill=req["skill"],
            status="ok",
            output={"branch": "main", "commit": "15ed880", "changed_files": 0, "behind": 2},
            duration_ms=31,
        )
        ws.send_json({"type": "result", "payload": out.model_dump(mode="json")})
        sync(ws)

    done = card(tc, req["card_id"])
    assert done["thread_id"] == "repo-status:priya.n:agenthub-v2"
    assert done["why"] == "2 commit(s) behind origin/main"
    assert tc.get(f"/v1/runner/requests/{req['id']}").json()["status"] == "done"
    acts = actions()
    for a in ["runner.connected", "runner.request", "runner.confirmed", "runner.result"]:
        assert a in acts
    result = next(e for e in audit.get_sink().entries if e.action == "runner.result")
    assert result.detail["skill"] == "repo-status@1.1.0"
    assert result.detail["digest"] == req["skill"]["digest"]


def test_asking_for_an_older_version_pins_it():
    with client() as tc, tc.websocket_connect("/v1/runner/ws") as ws:
        ws.send_json(hello())
        ws.receive_json()
        r = tc.post("/v1/runner/requests", json={**ASK, "version": "1.0.0"}, headers=USER)
        assert r.json()["skill"]["version"] == "1.0.0"
        assert ws.receive_json()["payload"]["skill"]["version"] == "1.0.0"


def test_409_when_the_runner_lacks_the_pinned_version():
    with client() as tc, tc.websocket_connect("/v1/runner/ws") as ws:
        ws.send_json(hello(versions=("1.0.0",)))
        ws.receive_json()
        r = tc.post("/v1/runner/requests", json=ASK, headers=USER)
        assert r.status_code == 409 and "repo-status@1.1.0" in r.json()["detail"]


def test_409_without_a_runner_and_422_for_bad_skills():
    with client() as tc:
        assert tc.post("/v1/runner/requests", json=ASK, headers=USER).status_code == 409
        bad = {**ASK, "version": "9.9.9"}
        assert tc.post("/v1/runner/requests", json=bad, headers=USER).status_code == 422
        wrong_inputs = {**ASK, "inputs": {"path": "/etc"}}
        assert tc.post("/v1/runner/requests", json=wrong_inputs, headers=USER).status_code == 422


def test_withdrawn_version_is_refused(tmp_path: Path):
    root = tmp_path / "runner-skills"
    shutil.copytree(DEFAULT_DIR, root, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "registry.json").write_text(
        json.dumps({"repo-status": {"default": "1.0.0", "allowed": ["1.0.0"]}})
    )
    set_skill_registry(SkillRegistry.load(root))
    with client() as tc:
        r = tc.post("/v1/runner/requests", json={**ASK, "version": "1.1.0"}, headers=USER)
        assert r.status_code == 422 and "withdrawn" in r.json()["detail"]
        skills = {s["version"]: s for s in tc.get("/v1/runner/skills").json()}
        assert skills["1.0.0"]["default"] and not skills["1.1.0"]["allowed"]


def test_result_from_a_different_version_is_dropped_and_audited():
    with client() as tc, tc.websocket_connect("/v1/runner/ws") as ws:
        ws.send_json(hello())
        ws.receive_json()
        req = tc.post("/v1/runner/requests", json=ASK, headers=USER).json()
        ws.receive_json()
        ws.send_json({"type": "ack", "payload": {"request_id": req["id"], "decision": "confirmed"}})
        other = REGISTRY.bundles["repo-status@1.0.0"].ref
        out = RunOutcome(request_id=req["id"], skill=other, status="ok", duration_ms=1)
        ws.send_json({"type": "result", "payload": out.model_dump(mode="json")})
        sync(ws)
    assert "runner.skill_mismatch" in actions()
    assert tc.get(f"/v1/runner/requests/{req['id']}").json()["status"] == "confirmed"


def test_decline_posts_a_didnt_run_card():
    with client() as tc, tc.websocket_connect("/v1/runner/ws") as ws:
        ws.send_json(hello())
        ws.receive_json()
        req = tc.post("/v1/runner/requests", json=ASK, headers=USER).json()
        ws.receive_json()
        ack = {"request_id": req["id"], "decision": "declined", "reason": "said no"}
        ws.send_json({"type": "ack", "payload": ack})
        sync(ws)
    assert "didn't run" in card(tc, req["card_id"])["title"]


def test_needs_a_token_outside_local():
    with client(Settings(env="prod")) as tc:
        with pytest.raises(Exception), tc.websocket_connect("/v1/runner/ws") as ws:  # noqa: B017
            ws.receive_json()


def test_must_say_hello_first():
    with client() as tc, tc.websocket_connect("/v1/runner/ws") as ws:
        ws.send_json({"type": "ack", "payload": {}})
        assert ws.receive_json()["type"] == "error"
