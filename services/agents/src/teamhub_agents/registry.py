"""Agent name -> graph builder, for every agent whose spec is not ``off``."""

from collections.abc import Callable

from teamhub_shared.models import AgentName

from teamhub_agents.specs import SPECS

REGISTRY: dict[AgentName, Callable] = {
    s.name: s.build for s in SPECS if s.status != "off" and s.build is not None
}
