"""Every agent's spec, in one list. Add an agent by adding its spec here."""

from teamhub_shared.models import AgentName

from teamhub_agents.spec import AgentSpec
from teamhub_agents.specs import briefing, incident, ops_watch, planned, release

SPECS: tuple[AgentSpec, ...] = (
    briefing.SPEC,
    release.SPEC,
    ops_watch.SPEC,
    incident.SPEC,
    planned.QUALITY,
)

BY_NAME: dict[AgentName, AgentSpec] = {s.name: s for s in SPECS}
