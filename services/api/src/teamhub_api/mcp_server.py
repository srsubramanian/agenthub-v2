"""Read-only MCP server so Claude Code and other agents can query the hub."""

from mcp.server.mcpserver import MCPServer
from teamhub_shared.parts import PART_TYPES, CardAction, catalog_schema

from teamhub_api.canvas import build_snapshot
from teamhub_api.store import get_store

mcp = MCPServer("teamhub", instructions="Read-only view of Team Hub canvas cards.")


@mcp.tool()
async def list_cards(team: str | None = None, limit: int = 10) -> list[dict]:
    """Top cards on a team's canvas, most urgent first, each with why it is there."""
    return [c.model_dump(mode="json") for c in (await get_store().list_cards(team))[:limit]]


@mcp.tool()
async def get_card(card_id: str) -> dict | None:
    """One card with its sources."""
    card = await get_store().get_card(card_id)
    return card.model_dump(mode="json") if card else None


@mcp.tool()
async def get_canvas(team: str) -> dict:
    """The team's canvas as one snapshot: briefing headline, on-call, and cards by urgency."""
    return (await build_snapshot(get_store(), team)).model_dump(mode="json")


@mcp.tool()
async def card_history(card_id: str) -> list[dict]:
    """Every version of a card, oldest first: who changed it, when, and the words they used."""
    return [v.model_dump(mode="json") for v in await get_store().card_versions(card_id)]


@mcp.tool()
def card_parts_catalog() -> dict:
    """The parts a card body may be composed from (JSON schema) and the fixed card actions."""
    return {
        "types": list(PART_TYPES),
        "actions": [a.value for a in CardAction],
        "schema": catalog_schema(),
    }
