"""Agent name -> graph builder. Phase 1: briefing and release."""

from collections.abc import Callable

from teamhub_shared.models import AgentName

from teamhub_agents.graphs import briefing, release

REGISTRY: dict[AgentName, Callable] = {
    AgentName.briefing: briefing.build_graph,
    AgentName.release: release.build_graph,
    # Phase 2: AgentName.quality, AgentName.ops_watch. Phase 3: AgentName.knowledge.
}
