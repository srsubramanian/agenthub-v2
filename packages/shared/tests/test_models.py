import pytest
from pydantic import ValidationError
from teamhub_shared import audit
from teamhub_shared.models import AgentName, Card, CardKind, ReviewDecision


def _card(**kw):
    base = dict(
        team="payments-core",
        agent=AgentName.release,
        thread_id="CHG-1042",
        kind=CardKind.go_no_go,
        title="Go/no-go for settlement 4.2",
        why="Window opens in 20 minutes",
        urgency=90,
    )
    return Card(**(base | kw))


def test_card_requires_why():
    with pytest.raises(ValidationError):
        _card(why="")


def test_card_urgency_bounds():
    with pytest.raises(ValidationError):
        _card(urgency=101)


def test_review_decision_values():
    assert ReviewDecision(decision="approve", reviewer="sam").decision == "approve"
    with pytest.raises(ValidationError):
        ReviewDecision(decision="ship-it", reviewer="sam")


def test_audit_redacts_sensitive_keys():
    sink = audit.MemoryAuditSink()
    audit.set_sink(sink)
    audit.record("release", "read", "CHG-1", {"pan": "4111", "nested": {"token": "x"}, "ok": 1})
    detail = sink.entries[0].detail
    assert detail["pan"] == "[redacted]"
    assert detail["nested"]["token"] == "[redacted]"
    assert detail["ok"] == 1
