"""Chat bar and click-and-ask: preview, keep (private), share, undo, reviews, notes, history."""

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from teamhub_api.assistant.graph import Assistant
from teamhub_api.deps import set_assistant
from teamhub_api.main import create_app, seed_demo
from teamhub_shared.config import get_settings

from .conftest import audit_actions

TEAM = "payments-core"
PRIYA = {"X-Teamhub-User": "priya.n"}
SAM = {"X-Teamhub-User": "sam.k"}
DANA = {"X-Teamhub-User": "dana.k"}


class FixedModel:
    """Returns a canned proposal, to test what the server lets through."""

    name = "fixed"

    def __init__(self, proposal: dict) -> None:
        self.proposal = proposal

    async def propose(self, context: dict) -> dict:
        self.context = context
        return self.proposal


@pytest.fixture
async def store(backend):
    await seed_demo(backend)
    return backend


@pytest.fixture
async def client(store):
    transport = httpx.ASGITransport(app=create_app(seed=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def canvas(client, headers=None) -> dict:
    return (await client.get(f"/v1/teams/{TEAM}/canvas", headers=headers or {})).json()


def card_by_title(snap: dict, start: str) -> dict:
    return next(c for c in snap["cards"] if c["title"].startswith(start))


async def ask(client, request, selection=None, headers=PRIYA) -> dict:
    res = await client.post(
        f"/v1/teams/{TEAM}/ask",
        json={"request": request, "selection": selection},
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()


async def test_click_and_ask_on_a_part_previews_without_changing_anything(client):
    release = card_by_title(await canvas(client), "Settlement 4.2 at risk")
    edit = await ask(
        client, "show only the failing gates", {"card_id": release["id"], "part_index": 1}
    )
    assert edit["status"] == "preview" and edit["visibility"] == "private"
    assert edit["ops"][0]["op"] == "replace_part"
    gates = edit["preview"][0]["parts"][1]["items"]
    assert gates and all(g["status"] in ("fail", "warn") for g in gates)
    # Nobody's canvas changed yet, not even the author's.
    for headers in (PRIYA, SAM):
        same = card_by_title(await canvas(client, headers), "Settlement 4.2 at risk")
        assert same["parts"] == release["parts"] and same["private_edit_id"] is None


async def test_kept_edit_is_private_until_shared_then_undo_restores(client):
    ci = card_by_title(await canvas(client), "Main is red")
    edit = await ask(client, "rename to Settlement build red", {"card_id": ci["id"]})
    kept = (await client.post(f"/v1/edits/{edit['id']}/keep", headers=PRIYA)).json()
    assert kept["status"] == "kept"

    mine = await canvas(client, PRIYA)
    assert card_by_title(mine, "Settlement build red")["private_edit_id"] == edit["id"]
    assert [e["id"] for e in mine["my_edits"]] == [edit["id"]]
    theirs = await canvas(client, SAM)
    assert card_by_title(theirs, "Main is red")["private_edit_id"] is None
    assert theirs["my_edits"] == []

    # Only the author can share.
    assert (await client.post(f"/v1/edits/{edit['id']}/share", headers=SAM)).status_code == 403
    shared = (await client.post(f"/v1/edits/{edit['id']}/share", headers=PRIYA)).json()
    assert shared["status"] == "shared" and shared["visibility"] == "team"
    assert card_by_title(await canvas(client, SAM), "Settlement build red")["version"] == 2

    versions = (await client.get(f"/v1/cards/{ci['id']}/versions")).json()
    assert [(v["version"], v["author"], v["change"]) for v in versions][-1] == (
        2,
        "priya.n",
        "edit.share",
    )
    assert versions[-1]["request"] == "rename to Settlement build red"

    undone = (await client.post(f"/v1/edits/{edit['id']}/undo", headers=SAM)).json()
    assert undone["status"] == "undone"
    back = card_by_title(await canvas(client, SAM), "Main is red")
    assert back["version"] == 3  # undo is a new version; history is never rewritten
    versions = (await client.get(f"/v1/cards/{ci['id']}/versions")).json()
    assert [v["change"] for v in versions] == ["demo.seed", "edit.share", "edit.undo"]


async def test_undo_refuses_when_the_card_changed_later(client):
    ci = card_by_title(await canvas(client), "Main is red")
    edit = await ask(client, "make this more urgent", {"card_id": ci["id"]})
    await client.post(f"/v1/edits/{edit['id']}/share", headers=PRIYA)
    await client.post(f"/v1/cards/{ci['id']}/pin", headers=SAM)
    res = await client.post(f"/v1/edits/{edit['id']}/undo", headers=PRIYA)
    assert res.status_code == 409


async def test_discard_throws_away_a_private_edit(client):
    ci = card_by_title(await canvas(client), "Main is red")
    edit = await ask(client, "hide this", {"card_id": ci["id"]})
    await client.post(f"/v1/edits/{edit['id']}/keep", headers=PRIYA)
    assert not any(c["id"] == ci["id"] for c in (await canvas(client, PRIYA))["cards"])
    res = await client.post(f"/v1/edits/{edit['id']}/discard", headers=PRIYA)
    assert res.json()["status"] == "discarded"
    assert any(c["id"] == ci["id"] for c in (await canvas(client, PRIYA))["cards"])


async def test_chat_bar_edits_the_whole_canvas(client):
    before = await canvas(client)
    edit = await ask(client, "hide cards below 20")
    hidden = {op["card_id"] for op in edit["ops"]}
    assert hidden and all(op["op"] == "hide_card" for op in edit["ops"])
    assert all(c["urgency"] < 20 for c in before["cards"] if c["id"] in hidden)
    await client.post(f"/v1/edits/{edit['id']}/share", headers=PRIYA)
    after = await canvas(client, SAM)
    assert not hidden & {c["id"] for c in after["cards"]}
    bring_back = await ask(client, "show all cards")
    assert {op["card_id"] for op in bring_back["ops"]} == hidden


async def test_server_drops_changes_outside_the_selection(client):
    snap = await canvas(client)
    ci, other = card_by_title(snap, "Main is red"), card_by_title(snap, "Refunds API")
    set_assistant(
        Assistant(
            FixedModel(
                {
                    "summary": "Changed two cards",
                    "ops": [
                        {"op": "set_urgency", "card_id": ci["id"], "urgency": 10},
                        {"op": "hide_card", "card_id": other["id"]},
                        {"op": "set_title", "card_id": ci["id"], "title": "4111 1111 1111 1111"},
                    ],
                }
            ),
            InMemorySaver(),
        )
    )
    edit = await ask(client, "calm this down", {"card_id": ci["id"]})
    assert [op["op"] for op in edit["ops"]] == ["set_urgency"]
    assert len(edit["issues"]) == 2
    assert [c["id"] for c in edit["preview"]] == [ci["id"]]


async def test_model_sees_only_the_selected_card(client):
    ci = card_by_title(await canvas(client), "Main is red")
    model = FixedModel({"summary": "nothing", "ops": []})
    set_assistant(Assistant(model, InMemorySaver()))
    edit = await ask(client, "what is this", {"card_id": ci["id"]})
    assert [c["id"] for c in model.context["cards"]] == [ci["id"]]
    assert edit["status"] == "empty"


async def test_card_numbers_in_a_request_are_refused(client):
    res = await client.post(
        f"/v1/teams/{TEAM}/ask", json={"request": "card 4111 1111 1111 1111"}, headers=PRIYA
    )
    assert res.status_code == 422


async def test_real_world_action_becomes_a_review_for_a_named_approver(client, store, monkeypatch):
    monkeypatch.setattr(get_settings(), "release_manager", "dana.k")
    release = card_by_title(await canvas(client), "Settlement 4.2 at risk")
    edit = await ask(client, "hold the release, main is red", {"card_id": release["id"]}, SAM)
    assert edit["status"] == "review_requested"
    assert edit["approver"] == "dana.k"  # the release manager, not the card owner (priya.n)
    assert edit["preview"] == []  # nothing on the canvas changes
    inbox = (await client.get("/v1/inbox/dana.k")).json()
    assert inbox[0]["kind"] == "review" and inbox[0]["status"] == "open"
    assert inbox[0]["thread_id"] == "CHG-1042"
    assert inbox[0]["payload"]["action"] == "hold_release"
    assert inbox[0]["payload"]["approver_role"] == "release_manager"

    decision = {"decision": "approve", "reviewer": "sam.k"}
    url = "/v1/reviews/CHG-1042/decision"
    for someone_else in (SAM, PRIYA):  # the card owner cannot approve a hold either
        assert (await client.post(url, json=decision, headers=someone_else)).status_code == 403
    res = await client.post(url, json=decision, headers=DANA)
    assert res.json()["status"] == "approved"
    assert (await client.get("/v1/inbox/dana.k")).json()[0]["status"] == "approved"
    actions = await audit_actions(store)
    assert "assistant.propose" in actions and "review.approve" in actions


@pytest.mark.parametrize(
    ("request_text", "action", "approver", "role"),
    [
        # Rollbacks: the affected team's on-call lead, from the on-call schedule (primary).
        ("roll back the release", "rollback", "priya.n", "on_call_lead"),
        # Status-page updates: the incident lead (from config here; nobody on the schedule).
        ("post a status update for this", "post_status_update", "lee.w", "incident_lead"),
        # Paging has no decided route yet: the card owner, as before.
        ("page the on-call about this", "page_on_call", "sam.k", None),
    ],
)
async def test_each_review_type_goes_to_its_approver(
    client, monkeypatch, request_text, action, approver, role
):
    monkeypatch.setattr(get_settings(), "incident_leads", {TEAM: "lee.w"})
    ci = card_by_title(await canvas(client), "Main is red")  # owned by sam.k
    edit = await ask(client, request_text, {"card_id": ci["id"]}, PRIYA)
    assert edit["status"] == "review_requested"
    assert edit["approver"] == approver
    (item,) = (await client.get(f"/v1/inbox/{approver}")).json()
    assert item["payload"]["action"] == action
    assert item["payload"]["approver_role"] == role


async def test_nobody_in_the_role_falls_back_to_the_default_approver(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "incident_leads", {})
    ci = card_by_title(await canvas(client), "Main is red")
    edit = await ask(client, "post a status update for this", {"card_id": ci["id"]}, PRIYA)
    assert edit["approver"] == get_settings().default_approver


async def test_notes_and_pins_go_straight_to_the_team(client):
    ci = card_by_title(await canvas(client), "Main is red")
    res = await client.post(
        f"/v1/cards/{ci['id']}/notes", json={"text": "Looking at it now"}, headers=SAM
    )
    assert res.status_code == 201
    snap = await canvas(client, PRIYA)
    assert snap["notes"][0]["text"] == "Looking at it now"
    await client.post(f"/v1/cards/{ci['id']}/pin", headers=SAM)
    assert card_by_title(await canvas(client, PRIYA), "Main is red")["pinned"] is True
    await client.post(f"/v1/cards/{ci['id']}/unpin", headers=SAM)
    assert card_by_title(await canvas(client, PRIYA), "Main is red")["pinned"] is False
    bad = await client.post(
        f"/v1/cards/{ci['id']}/notes", json={"text": "pan 4111111111111111"}, headers=SAM
    )
    assert bad.status_code == 422


async def test_every_change_lands_in_the_event_log(client):
    ci = card_by_title(await canvas(client), "Main is red")
    edit = await ask(client, "urgency 99", {"card_id": ci["id"]})
    await client.post(f"/v1/edits/{edit['id']}/keep", headers=PRIYA)
    await client.post(f"/v1/edits/{edit['id']}/share", headers=PRIYA)
    types = [e["type"] for e in (await client.get(f"/v1/teams/{TEAM}/events")).json()]
    assert types[:4] == ["edit.shared", "card.upserted", "edit.kept", "edit.preview"]
