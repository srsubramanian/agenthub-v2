"""What a graph is given: its own narrowed tools, its own questions, the model and the team.

A graph cannot reach a connector, an MCP client or another agent any other way, so the agent's
spec is the limit of what it can read and whom it can ask.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from teamhub_shared.llm import ClaudeJSON
from teamhub_shared.mcp_source import McpServers, mcp_backends
from teamhub_shared.models import AgentName
from teamhub_shared.tools import (
    AgentTools,
    EventHistory,
    MemoryEventHistory,
    ToolGateway,
    connector_backends,
    history_backends,
)

from teamhub_agents.consults import AgentAsk, ConsultBus
from teamhub_agents.spec import AgentSpec


@dataclass(frozen=True)
class AgentContext:
    team: str
    tools: AgentTools
    ask: AgentAsk
    llm: ClaudeJSON | None = None


class Runtime:
    """Builds each agent's context: one tool gateway per team, one consult bus for all agents."""

    def __init__(
        self,
        specs: Mapping[AgentName, AgentSpec],
        systems_for: Callable[[str], Any],
        llm: ClaudeJSON | None = None,
        history: EventHistory | None = None,
        mcp: McpServers | None = None,
    ) -> None:
        self.mcp = mcp
        self.specs = specs
        self.systems_for = systems_for
        self.llm = llm
        self.history = MemoryEventHistory() if history is None else history
        self.bus = ConsultBus(specs, self.tools)
        self._gateways: dict[str, ToolGateway] = {}

    def tools(self, spec: AgentSpec, team: str) -> AgentTools:
        if team not in self._gateways:
            backends = connector_backends(self.systems_for(team)) | history_backends(self.history)
            if self.mcp is not None:
                backends |= mcp_backends(self.mcp)
            self._gateways[team] = ToolGateway(backends)
        return self._gateways[team].for_agent(spec.name.value, team, spec.tools)

    def context(self, spec: AgentSpec, team: str) -> AgentContext:
        return AgentContext(team, self.tools(spec, team), self.bus.for_agent(spec, team), self.llm)


def context_for(
    spec: AgentSpec,
    systems: Any,
    team: str = "payments-core",
    llm: ClaudeJSON | None = None,
    history: EventHistory | None = None,
    mcp: McpServers | None = None,
) -> AgentContext:
    """One agent's context with its tools served by ``systems``. For tests and one-off runs."""
    from teamhub_agents.specs import BY_NAME  # noqa: PLC0415 - specs import the graphs

    specs = {**BY_NAME, spec.name: spec}
    return Runtime(specs, lambda _team: systems, llm, history, mcp).context(spec, team)
