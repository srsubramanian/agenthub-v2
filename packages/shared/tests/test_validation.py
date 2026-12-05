from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from teamhub_shared.models import (
    CardKind,
    NotRunReason,
    ValidationResult,
    ValidationRun,
    ValidationSchedule,
    ValidationStatus,
)
from teamhub_shared.parts import scrub
from teamhub_shared.validation import (
    card_id_for,
    due_slots,
    match_slot,
    missed_card,
    slot_thread,
    validation_card,
    validation_thread,
)

START = datetime(2026, 12, 7, 12, 2, tzinfo=UTC)  # Monday 07:02 in New York
BASE = {
    "team": "payments-core",
    "suite": "prod-validation",
    "suite_version": "1.4.0",
    "machine": "desk-01",
    "started_at": START,
    "finished_at": START + timedelta(minutes=6, seconds=12),
    "total": 48,
    "passed": 48,
}
SCHEDULE = ValidationSchedule(
    team="payments-core",
    suite="prod-validation",
    times=["07:00", "19:00"],
    timezone="America/New_York",
    owner="priya.n",
    machine="desk-01",
)
FAILURE = {"title": "checkout > pays with test card", "error": "Expected 200, got 502"}


def _run(result: ValidationResult, slot=None) -> ValidationRun:
    thread = validation_thread(result, slot)
    return ValidationRun(
        thread_id=thread,
        status=result.status,
        result=result,
        submitted_by="reporter:desk-01",
        card_id=card_id_for(result.team, thread, result.suite),
    )


def test_scrub_removes_secrets_emails_and_card_numbers():
    text = scrub(
        "\x1b[31mfailed\x1b[0m Bearer abc.def token=xyz password: hunter2 "
        "for qa.user@example.com card 4111 1111 1111 1111"
    )
    for leaked in ("abc.def", "xyz", "hunter2", "qa.user@example.com", "4111", "\x1b"):
        assert leaked not in text
    assert "[redacted]" in text and "[email]" in text


def test_failure_errors_are_scrubbed():
    result = ValidationResult(
        **BASE | {"passed": 47, "failed": 1},
        failures=[{"title": "login", "error": "otp=123456 rejected"}],
    )
    assert "123456" not in (result.failures[0].error or "")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"passed": 40}, "must equal total"),
        ({"passed": 47, "failed": 1}, "failures"),
        ({"trigger": "release"}, "release_id"),
        ({"outcome": "not_run"}, "not_run_reason"),
        ({"outcome": "not_run", "not_run_reason": "missed"}, "not_run_reason"),
        ({"finished_at": START - timedelta(seconds=1)}, "before started_at"),
        ({"report_url": "http://reports.local/x"}, "report_url"),
    ],
)
def test_result_rejects_inconsistent_input(change, message):
    with pytest.raises(ValidationError, match=message):
        ValidationResult(**BASE | change)


def test_status():
    assert ValidationResult(**BASE).status == ValidationStatus.passed
    flaky = ValidationResult(**BASE | {"passed": 46, "flaky": 2})
    assert flaky.status == ValidationStatus.flaky
    failed = ValidationResult(**BASE | {"passed": 47, "failed": 1}, failures=[FAILURE])
    assert failed.status == ValidationStatus.failed
    not_run = ValidationResult(
        **BASE | {"outcome": "not_run", "not_run_reason": "login_failed", "total": 0, "passed": 0}
    )
    assert not_run.status == ValidationStatus.not_run


def test_slots_follow_timezone_and_skip_weekends():
    saturday = datetime(2026, 12, 5, 23, 0, tzinfo=UTC)
    assert SCHEDULE.slots(saturday) == [datetime(2026, 12, 5, 0, 0, tzinfo=UTC)]  # Fri 19:00 NY
    monday = datetime(2026, 12, 7, 13, 30, tzinfo=UTC)
    assert due_slots(SCHEDULE, monday) == [datetime(2026, 12, 7, 12, 0, tzinfo=UTC)]


def test_scheduled_run_matches_its_slot_and_thread():
    result = ValidationResult(**BASE | {"trigger": "schedule"})
    slot = match_slot(result, [SCHEDULE])
    assert slot == datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    assert validation_thread(result, slot) == "prod-validation:20261207T1200Z"
    assert validation_thread(result, slot) == slot_thread(SCHEDULE.suite, slot)


def test_unscheduled_and_release_threads():
    manual = ValidationResult(**BASE)
    assert match_slot(manual, [SCHEDULE]) is None
    assert validation_thread(manual, None) == "prod-validation:manual-20261207T1202Z"
    release = ValidationResult(**BASE | {"trigger": "release", "release_id": "R-2026.12.3"})
    assert validation_thread(release, None) == "R-2026.12.3"


def test_passed_card_is_calm():
    result = ValidationResult(**BASE | {"trigger": "schedule"})
    slot = match_slot(result, [SCHEDULE])
    card = validation_card(_run(result, slot), SCHEDULE, slot)
    assert card.kind == CardKind.validation
    assert card.urgency == 20
    assert card.title == "Prod validation passed: 48 of 48 tests"
    assert card.owner == "priya.n"
    assert not card.part_issues


def test_failed_release_card_lists_failures_and_is_urgent():
    result = ValidationResult(
        **BASE | {"trigger": "release", "release_id": "R-2026.12.3", "passed": 46, "failed": 2},
        failures=[
            FAILURE | {"artifacts": ["prod-validation/pc/pv/2026/12/07/u1/checkout-1.png"]},
            {"title": "refund > shows receipt", "error": "Timeout 30000ms"},
        ],
        report_key="prod-validation/pc/pv/2026/12/07/u1/report.zip",
    )
    card = validation_card(_run(result))
    assert card.urgency == 85
    assert card.thread_id == "R-2026.12.3"
    assert card.title == "Prod validation for R-2026.12.3 failed: 2 of 48 tests"
    failed = next(p for p in card.parts if p.type == "status_list")
    assert [i.label for i in failed.items] == [FAILURE["title"], "refund > shows receipt"]
    assert [(s.system, s.ref) for s in card.sources] == [
        ("report", "/v1/validation/artifacts?key=prod-validation/pc/pv/2026/12/07/u1/report.zip"),
        (
            "screenshot",
            "/v1/validation/artifacts?key=prod-validation/pc/pv/2026/12/07/u1/checkout-1.png",
        ),
    ]
    assert "open_source" in card.actions
    assert not card.part_issues


def test_login_failure_card_asks_for_a_new_otp():
    result = ValidationResult(
        **BASE
        | {
            "outcome": "not_run",
            "not_run_reason": NotRunReason.login_failed,
            "total": 0,
            "passed": 0,
        }
    )
    card = validation_card(_run(result))
    assert card.title == "Prod validation didn't run"
    assert "OTP" in card.why
    assert card.urgency == 60


def test_missed_card_shares_the_slot_card_id():
    slot = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    card = missed_card(SCHEDULE, slot)
    late = ValidationResult(**BASE | {"trigger": "schedule"})
    assert card.id == _run(late, match_slot(late, [SCHEDULE])).card_id
    assert card.why == "No result arrived for the 07:00 run on desk-01"
    assert not card.part_issues


def test_artifact_keys_cannot_escape_their_prefix():
    with pytest.raises(ValidationError, match="'..'"):
        ValidationResult(**BASE, report_key="prod-validation/../secrets.zip")
