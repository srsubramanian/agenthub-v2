from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from teamhub_api.artifacts import FakeArtifactStore, S3ArtifactStore, get_artifacts
from teamhub_api.main import create_app
from teamhub_api.store import get_store
from teamhub_shared import audit
from teamhub_shared.config import Settings, get_settings

TOKEN = "test-ingest-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
START = datetime(2026, 12, 7, 12, 3, tzinfo=UTC)  # Monday 07:03 in New York
SETTINGS = Settings(
    env="local",
    validation_ingest_token=TOKEN,
    validation_schedules=[
        {
            "team": "payments-core",
            "suite": "prod-validation",
            "times": ["07:00"],
            "timezone": "America/New_York",
            "owner": "priya.n",
            "machine": "desk-01",
        }
    ],
)
PREFIX = "prod-validation/payments-core/prod-validation/"


def result(**change):
    body = {
        "team": "payments-core",
        "suite": "prod-validation",
        "suite_version": "1.4.0",
        "machine": "desk-01",
        "trigger": "schedule",
        "started_at": START.isoformat(),
        "finished_at": (START + timedelta(minutes=6)).isoformat(),
        "total": 3,
        "passed": 3,
    }
    return body | change


@pytest.fixture(autouse=True)
def _clean_store():
    get_store().clear()


@pytest.fixture
async def client():
    app = create_app(seed=False)
    app.dependency_overrides[get_settings] = lambda: SETTINGS
    app.dependency_overrides[get_artifacts] = FakeArtifactStore
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def canvas_cards(client):
    return (await client.get("/v1/cards", params={"team": "payments-core"})).json()


async def test_result_needs_the_ingest_token(client):
    r = await client.post("/v1/validation/results", json=result())
    assert r.status_code == 401
    r = await client.post(
        "/v1/validation/results", json=result(), headers={"Authorization": "Bearer nope"}
    )
    assert r.status_code == 401


async def test_result_is_refused_outside_local_without_a_token(client):
    client._transport.app.dependency_overrides[get_settings] = lambda: Settings(env="prod")
    r = await client.post("/v1/validation/results", json=result())
    assert r.status_code == 503


async def test_passing_scheduled_run_posts_a_calm_card(client):
    r = await client.post("/v1/validation/results", json=result(), headers=AUTH)
    assert r.status_code == 201
    run = r.json()
    assert run["status"] == "passed"
    assert run["thread_id"] == "prod-validation:20261207T1200Z"
    [card] = await canvas_cards(client)
    assert card["id"] == run["card_id"]
    assert card["kind"] == "validation"
    assert card["urgency"] == 20
    assert card["owner"] == "priya.n"
    runs = (await client.get("/v1/validation/runs", params={"team": "payments-core"})).json()
    assert [x["id"] for x in runs] == [run["id"]]
    assert "validation.result" in [e.action for e in audit.get_sink().entries]


async def test_upload_then_failed_run_links_artifacts(client):
    files = [
        {"name": "report.zip", "content_type": "application/zip", "size": 1000},
        {"name": "checkout-1.png", "content_type": "image/png", "size": 2000},
    ]
    r = await client.post(
        "/v1/validation/uploads",
        json={"team": "payments-core", "suite": "prod-validation", "files": files},
        headers=AUTH,
    )
    assert r.status_code == 201
    grant = r.json()
    assert grant["prefix"].startswith(PREFIX)
    keys = {f["name"]: f["key"] for f in grant["files"]}
    assert all(f["url"].startswith("https://") for f in grant["files"])

    body = result(
        trigger="release",
        release_id="R-2026.12.3",
        passed=2,
        failed=1,
        failures=[
            {"title": "checkout > pays", "error": "502", "artifacts": [keys["checkout-1.png"]]}
        ],
        report_key=keys["report.zip"],
    )
    run = (await client.post("/v1/validation/results", json=body, headers=AUTH)).json()
    assert run["thread_id"] == "R-2026.12.3"
    [card] = await canvas_cards(client)
    assert card["urgency"] == 85
    links = [s["ref"] for s in card["sources"]]
    assert links[0] == f"/v1/validation/artifacts?key={keys['report.zip']}"

    r = await client.get(links[1], headers={"X-Teamhub-User": "priya.n"})
    assert r.status_code == 307
    assert r.headers["location"] == f"https://artifacts.local.test/{keys['checkout-1.png']}?op=get"


async def test_result_rejects_keys_outside_its_prefix(client):
    body = result(report_key="prod-validation/other-team/prod-validation/x/report.zip")
    r = await client.post("/v1/validation/results", json=body, headers=AUTH)
    assert r.status_code == 422


async def test_artifact_redirect_refuses_other_keys(client):
    r = await client.get("/v1/validation/artifacts", params={"key": "secrets/creds.json"})
    assert r.status_code == 404


async def test_missed_run_card_then_late_result_replaces_it(client):
    now = datetime(2026, 12, 7, 13, 30, tzinfo=UTC)  # 08:30 New York, past the 60 min grace
    params = {"team": "payments-core", "now": now.isoformat()}
    posted = (await client.post("/v1/validation/check-missed", params=params)).json()
    assert [c["title"] for c in posted] == ["Prod validation didn't run"]
    # Idempotent: a second check posts nothing new.
    assert (await client.post("/v1/validation/check-missed", params=params)).json() == []

    late = result(started_at=START.isoformat())
    await client.post("/v1/validation/results", json=late, headers=AUTH)
    [card] = await canvas_cards(client)
    assert card["id"] == posted[0]["id"]
    assert card["title"] == "Prod validation passed: 3 of 3 tests"


async def test_login_failure_is_reported_as_not_run(client):
    body = result(outcome="not_run", not_run_reason="login_failed", total=0, passed=0)
    run = (await client.post("/v1/validation/results", json=body, headers=AUTH)).json()
    assert run["status"] == "not_run"
    [card] = await canvas_cards(client)
    assert "OTP" in card["why"]


def test_s3_presigned_put_requires_encryption(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake-secret-for-signing-only")
    store = S3ArtifactStore(
        Settings(validation_artifacts_bucket="th-artifacts", validation_artifacts_kms_key_id="k1")
    )
    url, headers = store.presign_put("prod-validation/a/b/report.zip", "application/zip", 10)
    signed = parse_qs(urlparse(url).query)["X-Amz-SignedHeaders"][0]
    assert "x-amz-server-side-encryption" in signed
    assert headers["x-amz-server-side-encryption"] == "aws:kms"
    assert headers["x-amz-server-side-encryption-aws-kms-key-id"] == "k1"
    assert "X-Amz-Expires=900" in url


async def test_store_keeps_runs_append_only_newest_first(backend):
    from teamhub_shared.models import ValidationResult, ValidationRun

    def run(n: int) -> ValidationRun:
        r = ValidationResult.model_validate(result(suite_version=f"1.4.{n}"))
        return ValidationRun(
            thread_id=f"t{n}", status=r.status, result=r, submitted_by="reporter", card_id="c"
        )

    first, second = run(1), run(2)
    await backend.add_validation_run(first)
    await backend.add_validation_run(second)
    found = await backend.list_validation_runs("payments-core", "prod-validation")
    assert [r.id for r in found] == [second.id, first.id]
    assert found[0].result.suite_version == "1.4.2"
    assert await backend.list_validation_runs("other-team") == []
