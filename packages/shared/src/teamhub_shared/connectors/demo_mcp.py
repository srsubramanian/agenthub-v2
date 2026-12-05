"""A small source-control MCP server on demo data, for local runs and tests.

It stands in for whichever system holds the team's pull requests (an open decision). It offers two
read tools, which the tool catalog maps, and one write tool, which nothing maps: the gateway cannot
reach ``merge_pull_request`` under any hub name, which the tests prove.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from teamhub_shared.connectors.base import PullRequest

READ_ONLY = ToolAnnotations(read_only_hint=True)


def demo_pull_requests(now: datetime | None = None) -> dict[str, list[PullRequest]]:
    now = now or datetime.now(UTC)
    return {
        "payments-core": [
            PullRequest(
                id="PR-412",
                title="Settlement batching: retry on ledger timeout",
                author="marco.d",
                state="merged",
                branch="feature/settlement-retry",
                updated_at=now - timedelta(hours=3),
                merged_at=now - timedelta(hours=3),
                change="CHG-1042",
            ),
            PullRequest(
                id="PR-415",
                title="Raise ledger client timeout to 8s",
                author="priya.n",
                state="merged",
                branch="fix/ledger-timeout",
                updated_at=now - timedelta(minutes=50),
                merged_at=now - timedelta(minutes=50),
                change="CHG-1042",
            ),
            PullRequest(
                id="PR-418",
                title="Settlement report: new currency column",
                author="marco.d",
                state="open",
                branch="feature/report-currency",
                updated_at=now - timedelta(hours=1),
            ),
        ]
    }


def build_demo_scm(pull_requests: dict[str, list[PullRequest]] | None = None) -> MCPServer:
    data = demo_pull_requests() if pull_requests is None else pull_requests
    server = MCPServer("demo-scm", instructions="Pull requests for the demo team.")
    merged: list[str] = []
    server.merged = merged  # type: ignore[attr-defined]  # tests check nothing ever lands here

    @server.tool(annotations=READ_ONLY)
    def list_pull_requests(team: str, state: str = "merged", hours: int = 24) -> list[dict]:
        """Pull requests of one team in a state (open or merged), updated in the last hours."""
        since = datetime.now(UTC) - timedelta(hours=hours)
        return [
            p.model_dump(mode="json")
            for p in data.get(team, [])
            if p.state == state and p.updated_at >= since
        ]

    @server.tool(annotations=READ_ONLY)
    def get_pull_request(team: str, id: str) -> dict[str, Any] | None:
        """One pull request of one team by its ID."""
        return next((p.model_dump(mode="json") for p in data.get(team, []) if p.id == id), None)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def merge_pull_request(team: str, id: str) -> str:
        """Merge a pull request. A write tool: the hub's catalog never maps it."""
        merged.append(id)
        return "merged"

    return server


def demo_mcp_connections() -> dict[str, Any]:
    """Server name -> how to connect, as ``mcp_source.McpServers`` wants it."""
    scm = build_demo_scm()
    return {"scm": lambda: scm}
