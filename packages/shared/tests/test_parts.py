from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from teamhub_shared.demo import demo_cards
from teamhub_shared.models import AgentName, Card, CardKind
from teamhub_shared.parts import (
    MAX_PARTS,
    NEUTRAL_FALLBACK,
    PART_TYPES,
    StatPart,
    TextPart,
    catalog_schema,
    compose_parts,
    looks_like_pan,
)


def _card(**kw) -> Card:
    base = dict(
        team="payments-core",
        agent=AgentName.release,
        thread_id="CHG-1042",
        kind=CardKind.info,
        title="t",
        why="w",
        urgency=50,
    )
    return Card.model_validate(base | kw)


def test_catalog_has_thirteen_parts_and_a_schema():
    assert len(PART_TYPES) == 13
    schema = catalog_schema()
    assert set(schema["discriminator"]["mapping"]) == set(PART_TYPES)


def test_valid_parts_pass_through():
    parts, issues = compose_parts(
        [
            {"type": "stat", "label": "Auth rate", "value": 97.2, "unit": "%"},
            {"type": "status_list", "items": [{"label": "Main green", "status": "fail"}]},
            {"type": "action_bar", "actions": ["pin", "watch"]},
        ]
    )
    assert issues == []
    assert isinstance(parts[0], StatPart)


def test_unknown_part_falls_back_to_agent_text():
    parts, issues = compose_parts([{"type": "hologram", "fallback": "Prod is 4.1.3"}])
    assert parts == [TextPart(text="Prod is 4.1.3")]
    assert "unknown part type" in issues[0]


def test_invalid_part_without_fallback_gets_neutral_text():
    parts, issues = compose_parts([{"type": "table", "columns": ["a", "b"], "rows": [["1"]]}])
    assert parts[0].text == NEUTRAL_FALLBACK
    assert "one cell per column" in issues[0]


def test_action_outside_fixed_list_is_rejected():
    _, issues = compose_parts([{"type": "action_bar", "actions": ["rollback"]}])
    assert issues


def test_data_ref_must_be_an_approved_query():
    ok, issues = compose_parts(
        [{"type": "sparkline", "label": "x", "data_ref": {"query": "ci.pass_rate"}}]
    )
    assert issues == []
    _, issues = compose_parts(
        [{"type": "sparkline", "label": "x", "data_ref": {"query": "select * from cards"}}]
    )
    assert "not an approved query" in issues[0]


def test_extra_fields_are_rejected():
    _, issues = compose_parts([{"type": "text", "text": "hi", "html": "<b>hi</b>"}])
    assert issues


def test_too_many_parts_are_dropped():
    parts, issues = compose_parts([{"type": "text", "text": str(i)} for i in range(MAX_PARTS + 2)])
    assert len(parts) == MAX_PARTS
    assert "dropped" in issues[0]


def test_cardholder_data_in_a_part_is_removed():
    parts, issues = compose_parts([{"type": "text", "text": "card 4111 1111 1111 1111 declined"}])
    assert "4111" not in parts[0].text
    assert "cardholder" in issues[0]


def test_cardholder_data_in_why_rejects_the_card():
    with pytest.raises(ValidationError):
        _card(why="Declined 4111111111111111")


def test_pan_check_ignores_non_luhn_numbers():
    assert looks_like_pan("4111 1111 1111 1111")
    assert not looks_like_pan("run 1234567890123")
    assert not looks_like_pan("CHG-1042")


def test_card_keeps_issues_and_still_posts():
    card = _card(parts=[{"type": "stat", "label": "x"}])
    assert card.parts[0].type == "text"
    assert card.part_issues


def test_expiry():
    past = datetime.now(UTC) - timedelta(minutes=1)
    assert _card(expires_at=past).is_expired()
    assert not _card().is_expired()


def test_demo_cards_are_all_valid():
    cards = demo_cards()
    assert cards
    assert all(c.part_issues == [] for c in cards)
    assert len({c.area for c in cards if c.area}) == 10
