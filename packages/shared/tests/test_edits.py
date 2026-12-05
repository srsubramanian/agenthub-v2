from teamhub_shared.editing import apply_ops
from teamhub_shared.edits import Selection, parse_ops
from teamhub_shared.models import Card

CARD = Card(
    id="card_a",
    team="payments-core",
    agent="release",
    thread_id="CHG-1042",
    kind="go_no_go",
    area="changes",
    title="Settlement 4.2",
    why="Window opens soon",
    urgency=80,
    parts=[
        {
            "type": "status_list",
            "items": [
                {"label": "Approved", "status": "ok"},
                {"label": "Main green", "status": "fail"},
            ],
        },
        {"type": "text", "text": "Hold drafted"},
    ],
)


def test_valid_ops_apply_to_a_copy():
    ops, issues = parse_ops(
        [
            {"op": "set_title", "card_id": "card_a", "title": "Settlement 4.2 (red)"},
            {"op": "set_urgency", "card_id": "card_a", "urgency": 95},
            {"op": "remove_part", "card_id": "card_a", "index": 1},
        ],
        None,
    )
    assert issues == []
    changed, applied, problems = apply_ops({"card_a": CARD}, ops)
    assert problems == [] and len(applied) == 3
    new = changed["card_a"]
    assert (new.title, new.urgency, len(new.parts)) == ("Settlement 4.2 (red)", 95, 1)
    assert CARD.title == "Settlement 4.2"  # original untouched


def test_bad_ops_are_dropped_one_by_one_with_a_reason():
    ops, issues = parse_ops(
        [
            {"op": "set_urgency", "card_id": "card_a", "urgency": 500},
            {"op": "delete_everything", "card_id": "card_a"},
            {"op": "set_title", "card_id": "card_a", "title": "PAN 4111 1111 1111 1111"},
            {
                "op": "add_part",
                "card_id": "card_a",
                "part": {"type": "action_bar", "actions": ["pin"]},
            },
            {"op": "set_owner", "card_id": "card_a", "owner": "me"},
            {"op": "hide_card", "card_id": "card_a"},
        ],
        None,
    )
    assert [op.op for op in ops] == ["hide_card"]
    assert len(issues) == 5
    assert any("cardholder" in i for i in issues)


def test_selection_limits_ops_to_the_selected_card_and_part():
    sel = Selection(card_id="card_a", part_index=0)
    ops, issues = parse_ops(
        [
            {"op": "remove_part", "card_id": "card_a", "index": 0},
            {"op": "remove_part", "card_id": "card_a", "index": 1},
            {"op": "set_title", "card_id": "card_a", "title": "x"},
            {"op": "hide_card", "card_id": "card_b"},
        ],
        sel,
    )
    assert [(op.op, op.index) for op in ops] == [("remove_part", 0)]
    assert len(issues) == 3


def test_only_one_review_per_request():
    raw = {"op": "request_action", "card_id": "card_a", "action": "hold_release", "reason": "red"}
    ops, issues = parse_ops([raw, raw], None)
    assert len(ops) == 1 and "one review" in issues[0]


def test_ops_that_no_longer_fit_are_reported():
    ops, _ = parse_ops([{"op": "remove_part", "card_id": "card_a", "index": 5}], None)
    changed, applied, problems = apply_ops({"card_a": CARD}, ops)
    assert changed == {} and applied == [] and "no part 5" in problems[0]


def test_card_number_next_to_other_digits_is_still_caught():
    # IDs with digits next to a card number must not hide it from the guard.
    raw = {"op": "set_title", "card_id": "card_30f52f0f4438", "title": "4111 1111 1111 1111"}
    ops, issues = parse_ops([raw], None)
    assert ops == [] and "cardholder" in issues[0]
