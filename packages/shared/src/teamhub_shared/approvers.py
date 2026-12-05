"""Who approves which review: the routing subra decided on 2026-12-05 (brief, decision 5).

- A release hold goes to the **release manager**.
- A rollback goes to the **on-call lead of the affected team**.
- A status-page update goes to the **incident lead**.

Rules decide: this is plain code, never a model choice, and agents never pick their own approver.
Who holds each role comes, in order, from the live on-call schedule (for the two on-call roles),
then from config (``TEAMHUB_RELEASE_MANAGER``, ``TEAMHUB_ON_CALL_LEADS``,
``TEAMHUB_INCIDENT_LEADS``), then ``TEAMHUB_DEFAULT_APPROVER``. A fallback is marked in
``Approver.source`` so the audit log shows that nobody held the role. For now role holders come
from config (decided 2026-12-05); moving them to a system such as ServiceNow groups is a later
decision, which is why the lookup takes the schedule and settings as inputs instead of calling a
system itself.

Actions with no decided route (``page_on_call``) keep the old rule: the card owner, else the
default approver.
"""

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel

from teamhub_shared.config import Settings, get_settings


class ApproverRole(StrEnum):
    release_manager = "release_manager"
    on_call_lead = "on_call_lead"
    incident_lead = "incident_lead"


ROLE_LABELS: dict[ApproverRole, str] = {
    ApproverRole.release_manager: "release manager",
    ApproverRole.on_call_lead: "on-call lead",
    ApproverRole.incident_lead: "incident lead",
}

# Review action -> the role that approves it. ``suggest_rollback`` is the incident orchestrator's
# name for a rollback it drafts; ``rollback`` is the same action asked for from the canvas.
ROUTES: dict[str, ApproverRole] = {
    "hold_release": ApproverRole.release_manager,
    "rollback": ApproverRole.on_call_lead,
    "suggest_rollback": ApproverRole.on_call_lead,
    "post_status_update": ApproverRole.incident_lead,
}

# On-call schedule roles that count as each role, most specific first (compared lower-case).
SCHEDULE_ROLES: dict[ApproverRole, tuple[str, ...]] = {
    ApproverRole.on_call_lead: ("on-call lead", "on call lead", "lead", "primary"),
    ApproverRole.incident_lead: ("incident lead", "incident commander"),
}

Source = Literal["schedule", "config", "card_owner", "default"]


class Approver(BaseModel):
    """The named person a review goes to, and why it is them."""

    handle: str
    role: ApproverRole | None = None  # None: the action has no decided route
    source: Source

    @property
    def fallback(self) -> bool:
        """True when nobody held the role and the default approver stands in."""
        return self.role is not None and self.source == "default"


def _field(shift: Any, name: str) -> Any:
    return shift.get(name) if isinstance(shift, Mapping) else getattr(shift, name, None)


def _from_schedule(role: ApproverRole, shifts: Iterable[Any]) -> str | None:
    wanted = SCHEDULE_ROLES.get(role, ())
    shifts = list(shifts)
    for name in wanted:
        for shift in shifts:
            if str(_field(shift, "role") or "").strip().lower() == name and _field(shift, "handle"):
                return str(_field(shift, "handle"))
    return None


def _from_config(role: ApproverRole, team: str, settings: Settings) -> str | None:
    if role == ApproverRole.release_manager:
        return settings.release_manager
    if role == ApproverRole.on_call_lead:
        return settings.on_call_leads.get(team)
    return settings.incident_leads.get(team)


def approver_for(
    action: str,
    team: str,
    *,
    shifts: Iterable[Any] = (),
    card_owner: str | None = None,
    settings: Settings | None = None,
) -> Approver:
    """The approver for ``action`` on ``team``. ``shifts`` is that team's on-call schedule
    (``OnCallShift``, ``OnCallSlot`` or plain dicts with ``role`` and ``handle``)."""
    settings = settings or get_settings()
    role = ROUTES.get(action)
    if role is None:
        if card_owner:
            return Approver(handle=card_owner, source="card_owner")
        return Approver(handle=settings.default_approver, source="default")
    handle = _from_schedule(role, shifts)
    if handle:
        return Approver(handle=handle, role=role, source="schedule")
    handle = _from_config(role, team, settings)
    if handle:
        return Approver(handle=handle, role=role, source="config")
    return Approver(handle=settings.default_approver, role=role, source="default")
