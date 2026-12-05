"""Read-only MCP server so Claude Code and other agents can query the hub."""

from mcp.server.mcpserver import MCPServer

from teamhub_api.store import get_store

mcp = MCPServer("teamhub", instructions="Read-only view of Team Hub canvas cards.")


@mcp.tool()
def list_cards(team: str | None = None, limit: int = 10) -> list[dict]:
    """Top cards on a team's canvas, most urgent first, each with why it is there."""
    return [c.model_dump(mode="json") for c in get_store().list_cards(team)[:limit]]


@mcp.tool()
def get_card(card_id: str) -> dict | None:
    """One card with its sources."""
    card = get_store().get_card(card_id)
    return card.model_dump(mode="json") if card else None
