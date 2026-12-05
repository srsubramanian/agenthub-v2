"""Approver routing (decided 2026-12-05): holds to the release manager, rollbacks to the affected
team's on-call lead, status-page updates to the incident lead."""

import pytest
from teamhub_shared.approvers import ROUTES, ApproverRole, approver_for
from teamhub_shared.config import Settings
from teamhub_shared.connectors.base import OnCallShift

TEAM = "payments-core"
SCHEDULE = [
    OnCallShift(team=TEAM, role="Secondary", person="Marco D.", handle="marco.d"),
    OnCallShift(team=TEAM, role="Primary", person="Priya N.", handle="priya.n"),
    OnCallShift(team=TEAM, role="Incident Commander", person="Lee W.", handle="lee.w"),
]
SETTINGS = Settings(
    release_manager="dana.k",
    on_call_leads={TEAM: "cfg.lead"},
    incident_leads={TEAM: "cfg.incident"},
    default_approver="fallback",
)


def route(action, shifts=SCHEDULE, settings=SETTINGS, owner="card.owner"):
    return approver_for(action, TEAM, shifts=shifts, card_owner=owner, settings=settings)


def test_the_three_decided_routes():
    assert ROUTES["hold_release"] == ApproverRole.release_manager
    assert ROUTES["rollback"] == ROUTES["suggest_rollback"] == ApproverRole.on_call_lead
    assert ROUTES["post_status_update"] == ApproverRole.incident_lead


def test_a_hold_goes_to_the_release_manager_not_the_card_owner():
    a = route("hold_release")
    assert (a.handle, a.role, a.source) == ("dana.k", ApproverRole.release_manager, "config")


@pytest.mark.parametrize("action", ["rollback", "suggest_rollback"])
def test_a_rollback_goes_to_the_teams_primary_on_call(action):
    a = route(action)
    assert (a.handle, a.role, a.source) == ("priya.n", ApproverRole.on_call_lead, "schedule")


def test_an_explicit_on_call_lead_beats_primary():
    shifts = [*SCHEDULE, {"role": "On-call lead", "handle": "olivia.l"}]
    assert route("rollback", shifts=shifts).handle == "olivia.l"


def test_a_status_update_goes_to_the_incident_commander_on_the_schedule():
    a = route("post_status_update")
    assert (a.handle, a.role, a.source) == ("lee.w", ApproverRole.incident_lead, "schedule")


def test_config_names_a_role_holder_the_schedule_does_not():
    assert route("rollback", shifts=[]).handle == "cfg.lead"
    assert route("post_status_update", shifts=[]).handle == "cfg.incident"


def test_a_shift_without_a_handle_cannot_approve():
    shifts = [{"role": "Primary", "handle": None}]
    assert route("rollback", shifts=shifts).source == "config"


def test_nobody_in_the_role_falls_back_and_says_so():
    bare = Settings(default_approver="fallback")
    for action in ROUTES:
        a = route(action, shifts=[], settings=bare)
        assert (a.handle, a.source, a.fallback) == ("fallback", "default", True)


def test_paging_keeps_the_old_rule_until_it_is_decided():
    a = route("page_on_call")
    assert (a.handle, a.role, a.source, a.fallback) == ("card.owner", None, "card_owner", False)
    assert route("page_on_call", owner=None).handle == "fallback"
