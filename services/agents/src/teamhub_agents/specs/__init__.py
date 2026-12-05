"""Every agent's spec, in one list. Add an agent by adding its spec here."""

from teamhub_shared.models import AgentName

from teamhub_agents.spec import AgentSpec
from teamhub_agents.specs import briefing, planned, release

SPECS: tuple[AgentSpec, ...] = (briefing.SPEC, release.SPEC, planned.QUALITY, planned.OPS_WATCH)

BY_NAME: dict[AgentName, AgentSpec] = {s.name: s for s in SPECS}
