"""What a graph is given: its own narrowed tools, the model and the team. Nothing else.

A graph cannot reach a connector, an MCP client or another agent any other way, so the agent's
spec is the limit of what it can read.
"""

from dataclasses import dataclass
from typing import Any

from teamhub_shared.llm import ClaudeJSON
from teamhub_shared.tools import AgentTools, ToolGateway, connector_backends

from teamhub_agents.spec import AgentSpec


@dataclass(frozen=True)
class AgentContext:
    team: str
    tools: AgentTools
    llm: ClaudeJSON | None = None


def context_for(
    spec: AgentSpec, systems: Any, team: str = "payments-core", llm: ClaudeJSON | None = None
) -> AgentContext:
    """The context for one agent and team, with its tools served by ``systems`` (connectors)."""
    gateway = ToolGateway(connector_backends(systems))
    return AgentContext(team, gateway.for_agent(spec.name.value, team, spec.tools), llm)
