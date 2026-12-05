"""MCP servers as a second source of tools behind the gateway (``tools.py``).

Only this module talks MCP. A server tool is reachable only through a catalog entry that binds it
(``ToolSpec.mcp``), and three things are checked on every call, before the tool runs:

- the tool still exists on the server;
- the digest of its name, description and input schema equals the pin in the catalog, so a server
  that changes what a tool means is refused until a person reviews it and re-pins;
- the server marks it read-only (required, never trusted alone: the catalog decides).

The client offers the server nothing to ask back: no elicitation, no sampling, no roots. A server
that asks a question mid-call gets an error and the call fails. Every call has a time limit.
Design: ``docs/specialist-agents.md`` section 2.
"""

import asyncio
import hashlib
import json
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from pydantic import BaseModel

from teamhub_shared.tools import CATALOG, Backend, McpBinding, ToolChanged, ToolSpec

# Returns what ``mcp.client.Client`` connects to: a server object (in memory, demo and tests) or
# the URL of a streamable HTTP server. Credentials stay inside the factory, from the environment.
Connect = Callable[[], Any]

TIMEOUT_SECONDS = 10.0
MAX_TOOL_PAGES = 20


def tool_pin(name: str, description: str | None, input_schema: Mapping[str, Any]) -> str:
    """The digest a catalog entry pins: what the tool is called, says it does, and accepts."""
    body = json.dumps(
        {"name": name, "description": description or "", "input_schema": input_schema},
        sort_keys=True,
    )
    return hashlib.sha256(body.encode()).hexdigest()


class McpServers:
    """The MCP servers this worker may read, by config name. One short connection per call."""

    def __init__(self, servers: Mapping[str, Connect], timeout: float = TIMEOUT_SECONDS) -> None:
        self.servers = dict(servers)
        self.timeout = timeout
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp")

    def _wait(self, work: Callable[[], Any]) -> Any:
        # Graphs are synchronous and the MCP client is not, so each call gets its own event loop
        # on a worker thread, and the caller stops waiting at the time limit either way.
        future = self._pool.submit(lambda: asyncio.run(asyncio.wait_for(work(), self.timeout)))
        try:
            return future.result(timeout=self.timeout + 1)
        except (FutureTimeout, TimeoutError) as exc:
            future.cancel()
            raise TimeoutError(f"no answer within {self.timeout:g}s") from exc

    def _client(self, server: str) -> Any:
        from mcp.client import Client  # noqa: PLC0415 - only a process that reads MCP needs it

        # No elicitation, sampling or roots callbacks: the server cannot ask us anything.
        return Client(
            self.servers[server](), read_timeout_seconds=self.timeout, raise_exceptions=False
        )

    async def _tools(self, client: Any) -> dict[str, Any]:
        """Every tool the server offers, by name. A name offered twice maps to ``None``: which
        definition would run is unknown, so it can never match a pin."""
        found: dict[str, Any] = {}
        cursor = None
        for _ in range(MAX_TOOL_PAGES):
            page = await client.list_tools(cursor=cursor, cache_mode="bypass")
            for tool in page.tools:
                found[tool.name] = None if tool.name in found else tool
            cursor = page.next_cursor
            if not cursor:
                return found
        raise RuntimeError(f"the server lists more than {MAX_TOOL_PAGES} pages of tools")

    def pins(self, server: str) -> dict[str, dict[str, Any]]:
        """What the server offers now: each tool's pin and read-only mark. For review and re-pin."""

        async def work() -> dict[str, dict[str, Any]]:
            async with self._client(server) as client:
                return {
                    name: {
                        "pin": tool_pin(t.name, t.description, t.input_schema),
                        "read_only": bool(t.annotations and t.annotations.read_only_hint),
                    }
                    for name, t in (await self._tools(client)).items()
                    if t is not None
                }

        return self._wait(work)

    def call(self, binding: McpBinding, arguments: dict[str, Any]) -> Any:
        async def work() -> tuple[str | None, Any]:
            # Verdicts are returned, not raised, inside the connection: the client's task group
            # would wrap an exception raised here.
            async with self._client(binding.server) as client:
                tools = await self._tools(client)
                if binding.tool not in tools:
                    return "the server no longer offers it", None
                tool = tools[binding.tool]
                if tool is None:
                    return "the server offers it twice", None
                if tool_pin(tool.name, tool.description, tool.input_schema) != binding.pin:
                    return "its name, description or input schema changed", None
                if not (tool.annotations and tool.annotations.read_only_hint is True):
                    return "the server does not mark it read-only", None
                return None, await client.call_tool(binding.tool, arguments)

        changed, result = self._wait(work)
        if changed:
            raise ToolChanged(changed)
        if result.is_error:
            raise RuntimeError("the server returned an error")
        structured = result.structured_content
        if structured is None:
            # Text only: there is nothing typed to read, and that is not the same as "none found".
            raise RuntimeError("the server returned no structured result")
        # A tool that returns a list or a bare value is wrapped as {"result": ...}.
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured


def mcp_backends(
    servers: McpServers, catalog: Mapping[str, ToolSpec] | None = None
) -> dict[str, Backend]:
    """Serve the catalog's MCP tools from the configured servers; others serve nothing."""

    def backend(binding: McpBinding) -> Backend:
        def read(team: str, args: BaseModel) -> list[Any]:
            return binding.items(servers.call(binding, binding.arguments(team, args)))

        return read

    return {
        name: backend(spec.mcp)
        for name, spec in (CATALOG if catalog is None else catalog).items()
        if spec.mcp is not None and spec.mcp.server in servers.servers
    }


def pin_report(servers: McpServers, catalog: Mapping[str, ToolSpec] | None = None) -> list[str]:
    """One line per MCP tool: mapped and matching, mapped but changed, or not mapped (invisible)."""
    catalog = CATALOG if catalog is None else catalog
    lines: list[str] = []
    for server in sorted(servers.servers):
        offered = servers.pins(server)
        mapped = {s.mcp.tool: s for s in catalog.values() if s.mcp and s.mcp.server == server}
        for name, seen in sorted(offered.items()):
            spec = mapped.get(name)
            if spec is None:
                state = "not mapped (agents cannot reach it)"
            elif spec.mcp.pin != seen["pin"]:
                state = f"CHANGED, refused as {spec.name}; review it, then pin {seen['pin']}"
            elif not seen["read_only"]:
                state = f"NOT MARKED READ-ONLY, refused as {spec.name}"
            else:
                state = f"ok as {spec.name}"
            lines.append(f"{server}.{name}: {state}")
        lines += [
            f"{server}.{name}: GONE, refused as {spec.name}"
            for name, spec in sorted(mapped.items())
            if name not in offered
        ]
    return lines


if __name__ == "__main__":
    from teamhub_shared.connectors.demo_mcp import demo_mcp_connections

    print("\n".join(pin_report(McpServers(demo_mcp_connections()))))
