"""Workstream ownership: the canvas lists owners, anyone claims an unowned workstream, the lead can
undo it, and only the owner changes a workstream's cards on the team canvas."""

import httpx
import pytest
from teamhub_api.main import create_app, seed_demo
from teamhub_shared.config import get_settings

from .conftest import audit_actions

TEAM = "payments-core"
PRIYA = {"X-Teamhub-User": "priya.n"}  # team lead in these tests
SAM = {"X-Teamhub-User": "sam.k"}
ANA = {"X-Teamhub-User": "ana.r"}  # owns vulnerability break-fixes


@pytest.fixture
async def store(backend, monkeypatch):
    monkeypatch.setattr(get_settings(), "team_leads", {TEAM: "priya.n"})
    await seed_demo(backend)
    return backend


@pytest.fixture
async def client(store):
    transport = httpx.ASGITransport(app=create_app(seed=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def canvas(client, headers=SAM) -> dict:
    return (await client.get(f"/v1/teams/{TEAM}/canvas", headers=headers)).json()


def area(snap: dict, area_id: str) -> dict:
    return next(a for a in snap["areas"] if a["id"] == area_id)


async def test_canvas_lists_workstreams_and_places_every_card(client):
    snap = await canvas(client)
    security = area(snap, "security")
    assert [(w["id"], w["owner"]) for w in security["workstreams"]] == [
        ("vuln-break-fixes", "ana.r"),
        ("audit-evidence", None),
    ]
    # An area with no defined workstream still gets one unowned default.
    assert [w["id"] for w in area(snap, "pipelines")["workstreams"]] == ["pipelines"]
    # Every card on an area names its workstream, defaulting to the area's first.
    assert all(c["workstream"] for c in snap["cards"] if c["area"])
    env = next(c for c in snap["cards"] if c["area"] == "environments")
    assert env["workstream"] == "environments"
    assert snap["lead"] == "priya.n"
    assert snap["break_in_urgency"] == 85


async def test_anyone_claims_an_unowned_workstream_and_the_lead_is_told(client, store):
    res = await client.post(f"/v1/teams/{TEAM}/workstreams/audit-evidence/claim", headers=SAM)
    assert res.status_code == 200, res.text
    assert res.json()["owner"] == "sam.k" and res.json()["claimed_at"]
    snap = await canvas(client)
    assert area(snap, "security")["workstreams"][1]["owner"] == "sam.k"

    inbox = (await client.get("/v1/inbox/priya.n")).json()
    told = [i for i in inbox if i["thread_id"] == f"WS-{TEAM}-audit-evidence"]
    assert told and told[0]["title"] == "sam.k claimed Audit evidence"
    assert "workstream.claim" in await audit_actions(store)
    assert any(e.type == "workstream.claimed" for e in await store.events(TEAM))


async def test_claiming_an_implicit_area_default_stores_it(client):
    res = await client.post(f"/v1/teams/{TEAM}/workstreams/environments/claim", headers=SAM)
    assert res.json()["owner"] == "sam.k"
    snap = await canvas(client)
    assert area(snap, "environments")["workstreams"][0]["owner"] == "sam.k"


async def test_owned_workstream_cannot_be_claimed_from_its_owner(client):
    res = await client.post(f"/v1/teams/{TEAM}/workstreams/vuln-break-fixes/claim", headers=SAM)
    assert res.status_code == 409
    assert "ana.r" in res.json()["detail"]


async def test_anonymous_cannot_claim(client):
    res = await client.post(f"/v1/teams/{TEAM}/workstreams/audit-evidence/claim")
    assert res.status_code == 401


async def test_lead_can_undo_a_claim_and_others_cannot(client, store):
    await client.post(f"/v1/teams/{TEAM}/workstreams/audit-evidence/claim", headers=SAM)
    url = f"/v1/teams/{TEAM}/workstreams/audit-evidence/release"
    assert (await client.post(url, headers=ANA)).status_code == 403
    res = await client.post(url, headers=PRIYA)
    assert res.status_code == 200 and res.json()["owner"] is None
    assert any(e.type == "workstream.claim_undone" for e in await store.events(TEAM))


async def test_owner_can_release(client):
    url = f"/v1/teams/{TEAM}/workstreams/vuln-break-fixes/release"
    res = await client.post(url, headers=ANA)
    assert res.json()["owner"] is None


async def test_only_the_owner_can_share_a_change_to_their_cards(client):
    snap = await canvas(client)
    card = next(c for c in snap["cards"] if c["title"].startswith("1 high finding"))
    selection = {"card_id": card["id"]}

    async def ask_and_share(headers):
        res = await client.post(
            f"/v1/teams/{TEAM}/ask",
            json={"request": "rename to XML parser fix", "selection": selection},
            headers=headers,
        )
        assert res.status_code == 201, res.text
        edit = res.json()
        if edit["status"] != "preview":
            pytest.skip("the rules model made no change for this request")
        # Keeping a change for yourself is always allowed.
        kept = await client.post(f"/v1/edits/{edit['id']}/keep", headers=headers)
        assert kept.status_code == 200
        return await client.post(f"/v1/edits/{edit['id']}/share", headers=headers)

    blocked = await ask_and_share(SAM)
    assert blocked.status_code == 403
    assert "only ana.r can change cards in Vulnerability break-fixes" in blocked.json()["detail"]

    allowed = await ask_and_share(ANA)
    assert allowed.status_code == 200, allowed.text


async def test_define_keeps_existing_owners(client):
    defs = [
        {"id": "vuln-break-fixes", "team": TEAM, "area": "security", "label": "Vuln fixes"},
        {"id": "audit-evidence", "team": TEAM, "area": "security", "label": "Audit evidence"},
    ]
    res = await client.put(f"/v1/teams/{TEAM}/workstreams", json=defs, headers=PRIYA)
    assert res.status_code == 200
    got = {w["id"]: w for w in res.json() if w["area"] == "security"}
    assert got["vuln-break-fixes"]["owner"] == "ana.r"
    assert got["vuln-break-fixes"]["label"] == "Vuln fixes"
