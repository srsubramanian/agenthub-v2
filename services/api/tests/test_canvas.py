import httpx
import pytest
from teamhub_api.main import create_app, seed_demo
from teamhub_api.store import get_store

CARD = {
    "team": "payments-core",
    "agent": "release",
    "thread_id": "CHG-1042",
    "kind": "go_no_go",
    "area": "changes",
    "title": "Go/no-go for settlement 4.2",
    "why": "Window opens in 20 minutes",
    "urgency": 90,
}


@pytest.fixture(autouse=True)
def _clean_store():
    get_store().clear()


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=create_app(seed=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_empty_canvas_is_quiet(client):
    snap = (await client.get("/v1/teams/payments-core/canvas")).json()
    assert snap["cards"] == []
    assert snap["briefing"]["headline"].startswith("All quiet")
    assert len(snap["areas"]) == 10


async def test_briefing_card_feeds_the_strip_not_the_tiles(client):
    await client.post(
        "/v1/cards",
        json=CARD
        | {
            "kind": "briefing",
            "agent": "briefing",
            "area": None,
            "title": "Release tonight",
            "parts": [{"type": "text", "text": "Main is red"}],
        },
    )
    await client.post("/v1/cards", json=CARD)
    snap = (await client.get("/v1/teams/payments-core/canvas")).json()
    assert snap["briefing"]["headline"] == "Release tonight"
    assert snap["briefing"]["detail"] == "Main is red"
    assert [c["kind"] for c in snap["cards"]] == ["go_no_go"]


async def test_data_refs_are_resolved(client):
    parts = [
        {"type": "sparkline", "label": "Pass rate", "data_ref": {"query": "ci.pass_rate"}},
        {"type": "stat", "label": "Budget", "data_ref": {"query": "slo.error_budget_left"}},
    ]
    await client.post("/v1/cards", json=CARD | {"parts": parts})
    (card,) = (await client.get("/v1/teams/payments-core/canvas")).json()["cards"]
    assert len(card["parts"][0]["points"]) > 1
    assert card["parts"][1]["value"] == 38.0


async def test_bad_part_is_stored_as_text_and_audited(client):
    from teamhub_shared import audit

    sink = audit.MemoryAuditSink()
    audit.set_sink(sink)
    r = await client.post("/v1/cards", json=CARD | {"parts": [{"type": "iframe", "src": "x"}]})
    assert r.status_code == 201
    assert r.json()["parts"][0]["type"] == "text"
    assert r.json()["part_issues"]
    assert sink.entries[-1].action == "card.parts_replaced"


async def test_validate_is_a_dry_run(client):
    r = await client.post("/v1/cards/validate", json=CARD | {"parts": [{"type": "nope"}]})
    assert r.json()["part_issues"]
    assert get_store().cards == {}


async def test_expired_cards_leave_the_canvas(client):
    await client.post("/v1/cards", json=CARD | {"expires_at": "2020-01-01T00:00:00Z"})
    assert (await client.get("/v1/teams/payments-core/canvas")).json()["cards"] == []


async def test_catalog_lists_parts_and_queries(client):
    cat = (await client.get("/v1/catalog/parts")).json()
    assert "status_list" in cat["types"]
    assert "pin" in cat["actions"]
    queries = (await client.get("/v1/catalog/queries")).json()
    assert any(q["name"] == "ci.pass_rate" for q in queries)


async def test_on_call_is_set_by_agents(client):
    slots = [{"role": "Primary", "person": "Priya N."}]
    await client.put("/v1/teams/payments-core/on-call", json=slots)
    snap = (await client.get("/v1/teams/payments-core/canvas")).json()
    assert snap["on_call"][0]["person"] == "Priya N."


async def test_demo_seed_fills_one_team(client):
    await seed_demo(get_store())
    snap = (await client.get("/v1/teams/payments-core/canvas")).json()
    assert snap["team_name"] == "Payments Core"
    assert snap["on_call"]
    assert len({c["area"] for c in snap["cards"]}) == 10
    assert snap["cards"][0]["urgency"] == max(c["urgency"] for c in snap["cards"])
