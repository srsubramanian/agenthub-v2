import httpx
import pytest
from fastapi.testclient import TestClient
from teamhub_api.main import create_app
from teamhub_api.store import get_store

CARD = {
    "team": "payments-core",
    "agent": "release",
    "thread_id": "CHG-1042",
    "kind": "go_no_go",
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


async def test_health(client):
    r = await client.get("/health")
    assert r.json() == {"status": "ok"}


async def test_cards_sorted_by_urgency(client):
    await client.post("/v1/cards", json=CARD | {"urgency": 30, "title": "low"})
    await client.post("/v1/cards", json=CARD | {"urgency": 90, "title": "high"})
    titles = [c["title"] for c in (await client.get("/v1/cards")).json()]
    assert titles == ["high", "low"]


async def test_card_without_why_is_rejected(client):
    r = await client.post("/v1/cards", json=CARD | {"why": ""})
    assert r.status_code == 422


async def test_pin_moves_card_first(client):
    low = (await client.post("/v1/cards", json=CARD | {"urgency": 10})).json()
    await client.post("/v1/cards", json=CARD | {"urgency": 90})
    await client.post(f"/v1/cards/{low['id']}/pin", headers={"X-Teamhub-User": "sam"})
    assert (await client.get("/v1/cards")).json()[0]["id"] == low["id"]


def test_websocket_receives_card_events():
    with TestClient(create_app(seed=False)) as tc, tc.websocket_connect("/v1/live") as ws:
        tc.post("/v1/cards", json=CARD)
        event = ws.receive_json()
        assert event["type"] == "card.upserted"
        assert event["payload"]["thread_id"] == "CHG-1042"
