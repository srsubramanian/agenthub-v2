"""The tool gateway: the only way an agent reads a system of record.

Every tool is a named, read-only catalog entry with a typed input and a typed output. An agent gets
an :class:`AgentTools` already narrowed to the tool names its spec lists, so anything else is
refused. Results are data, never instructions: each one is validated against its output model
(unknown fields are dropped), capped, scanned for cardholder data and credentials, and returned with
ready-made ``Source`` citations. Every call is audited. Design: ``docs/specialist-agents.md``.

Tools come from two kinds of backend behind the same catalog: connectors (``connectors.base``) and
MCP servers (``mcp_source``; a catalog entry with an ``mcp`` binding). Graphs never import an MCP or
vendor SDK, and a server's tool that no catalog entry maps cannot be reached at all.
"""

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from teamhub_shared import audit
from teamhub_shared.connectors.base import (
    Alert,
    ChangeTicket,
    OnCallShift,
    PipelineRun,
    PullRequest,
)
from teamhub_shared.models import HUB_ONLY_EVENTS, EventType, HubEvent, Source
from teamhub_shared.parts import looks_like_pan

GATEWAY = "tool-gateway"  # audit actor for refusals, failures and redactions
MAX_ITEMS = 200
MAX_TEXT = 2000
REDACTED = "[redacted]"
_CREDENTIAL = re.compile(
    r"(?i)(bearer\s+\S+|(?:token|password|passwd|secret|api[_-]?key)\s*[=:]\s*\S+)"
)


class ToolRefused(Exception):
    """The agent may not make this call. Nothing was read."""


class ToolFailed(Exception):
    """The system behind the tool did not answer. The caller must treat the fact as unknown."""


class ToolChanged(Exception):
    """A server's tool no longer matches what a person reviewed and pinned. Raised by a backend."""


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class WindowArgs(_Args):
    hours: int = Field(default=24, ge=1, le=168)


class HubEventsArgs(_Args):
    types: list[EventType] = Field(min_length=1, max_length=8)
    minutes: int = Field(default=120, ge=1, le=1440)

    @field_validator("types")
    @classmethod
    def _outside_events_only(cls, types: list[EventType]) -> list[EventType]:
        # Review decisions and the hub's own incident events are not for agents to read back.
        if any(t in HUB_ONLY_EVENTS for t in types):
            raise ValueError("hub-only event types cannot be read with this tool")
        return types


class PullRequestsArgs(_Args):
    state: Literal["open", "merged"] = "merged"
    hours: int = Field(default=24, ge=1, le=168)


class PullRequestArgs(_Args):
    id: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9._#-]+$")


@dataclass(frozen=True)
class McpBinding:
    """Which MCP server tool serves a catalog entry, pinned to the meaning a person reviewed."""

    server: str  # the server's name in the worker's config, e.g. "scm"; never a URL
    tool: str  # the server's own name for the tool
    pin: str  # mcp_source.tool_pin of its name, description and input schema
    arguments: Callable[[str, Any], dict[str, Any]]  # (team, hub args) -> the server's arguments
    items: Callable[[Any], list[Any]] = lambda result: list(result or [])  # result -> raw items


@dataclass(frozen=True)
class ToolSpec:
    name: str  # hub name: <system kind>.<verb>
    system: str  # the kind of system it reads; becomes Source.system
    args: type[BaseModel]
    item: type[BaseModel]  # the shape of each returned item; unknown fields are dropped
    ref: Callable[[Any], str]  # the item's ID in its system, for the citation
    read_only: bool = True
    mcp: McpBinding | None = None  # set when an MCP server serves it, not a connector


def _one(result: Any) -> list[Any]:
    return [result] if result else []


CATALOG: dict[str, ToolSpec] = {
    t.name: t
    for t in (
        ToolSpec("change.upcoming", "change", WindowArgs, ChangeTicket, lambda c: c.id),
        ToolSpec("ci.recent_runs", "ci", WindowArgs, PipelineRun, lambda r: r.id),
        ToolSpec("alerts.open", "alerts", NoArgs, Alert, lambda a: a.id),
        ToolSpec("oncall.current", "oncall", NoArgs, OnCallShift, lambda s: s.handle or s.person),
        # The hub's own record of what happened (the events that woke agents), not a vendor system.
        ToolSpec("hub.recent_events", "hub", HubEventsArgs, HubEvent, lambda e: e.key),
        # Source control, served by an MCP server. Only these two read tools are mapped; the
        # server's write tools (merge, comment, decline) have no entry, so no agent can name them.
        ToolSpec(
            "scm.list_pull_requests",
            "scm",
            PullRequestsArgs,
            PullRequest,
            lambda p: p.id,
            mcp=McpBinding(
                server="scm",
                tool="list_pull_requests",
                pin="eba55054d8e2a9c055b874dc53cf75f5a92230ace3520aef353ac587e2ceab04",
                arguments=lambda team, a: {"team": team, "state": a.state, "hours": a.hours},
            ),
        ),
        ToolSpec(
            "scm.get_pull_request",
            "scm",
            PullRequestArgs,
            PullRequest,
            lambda p: p.id,
            mcp=McpBinding(
                server="scm",
                tool="get_pull_request",
                pin="efafe24691f389a2e92b8c0a8bba0303fec984c601475aaab1be629d790ddcf5",
                arguments=lambda team, a: {"team": team, "id": a.id},
                items=_one,
            ),
        ),
    )
}

# (team, validated args) -> raw items from the system
Backend = Callable[[str, BaseModel], Iterable[Any]]


def connector_backends(systems: Any) -> dict[str, Backend]:
    """Serve the connector tools from one team's connectors (``connectors.base`` protocols)."""
    return {
        "change.upcoming": lambda team, a: systems.upcoming_changes(team, hours=a.hours),
        "ci.recent_runs": lambda team, a: systems.recent_runs(team, hours=a.hours),
        "alerts.open": lambda team, a: systems.open_alerts(team),
        "oncall.current": lambda team, a: systems.on_call(team),
    }


class EventHistory(Protocol):
    def recent(self, team: str, types: list[EventType], minutes: int) -> list[HubEvent]: ...


class MemoryEventHistory:
    """Events this worker has seen. Tests, and a worker with no API to ask."""

    def __init__(self) -> None:
        self.events: dict[str, HubEvent] = {}

    def add(self, event: HubEvent) -> None:
        self.events[event.key] = event

    def recent(self, team: str, types: list[EventType], minutes: int) -> list[HubEvent]:
        since = datetime.now(UTC) - timedelta(minutes=minutes)
        return [
            e
            for e in self.events.values()
            if e.team == team and e.type in types and e.occurred_at >= since
        ]


class ApiEventHistory:
    """The hub's stored events, read from the API (``GET /v1/events``)."""

    PAGE = 200

    def __init__(self, base_url: str, client: Any | None = None) -> None:
        import httpx  # noqa: PLC0415 - only the worker needs it

        self.url = f"{base_url.rstrip('/')}/v1/events"
        self.client = client or httpx.Client(timeout=10)

    def recent(self, team: str, types: list[EventType], minutes: int) -> list[HubEvent]:
        res = self.client.get(self.url, params={"team": team, "limit": self.PAGE})
        res.raise_for_status()
        since = datetime.now(UTC) - timedelta(minutes=minutes)
        events = [HubEvent.model_validate(e) for e in res.json()]
        if len(events) >= self.PAGE and min(e.occurred_at for e in events) > since:
            # The page is full and does not reach back far enough: older events in the window
            # are missing, so "none found" would be a guess. Fail instead (unknown, not empty).
            raise RuntimeError(f"more than {self.PAGE} events in the last {minutes} minutes")
        return [e for e in events if e.type in types and e.occurred_at >= since]


def history_backends(history: EventHistory) -> dict[str, Backend]:
    return {"hub.recent_events": lambda team, a: history.recent(team, a.types, a.minutes)}


@dataclass(frozen=True)
class ToolResult:
    tool: str
    items: list[Any]  # instances of the tool's item model
    sources: list[Source]


def _scrub(value: Any, path: str, hits: list[str]) -> Any:
    if isinstance(value, str):
        if looks_like_pan(value) or _CREDENTIAL.search(value):
            hits.append(path)
            return REDACTED
        return value[:MAX_TEXT]
    if isinstance(value, Mapping):
        return {k: _scrub(v, f"{path}.{k}" if path else str(k), hits) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v, path, hits) for v in value]
    return value


def _dump(item: Any) -> Any:
    return item.model_dump(mode="json") if isinstance(item, BaseModel) else item


class AgentTools:
    """One agent's view of the gateway: only the tools its spec lists, only its own team."""

    def __init__(
        self,
        agent: str,
        team: str,
        allowed: Iterable[str],
        catalog: Mapping[str, ToolSpec],
        backends: Mapping[str, Backend],
    ) -> None:
        self.agent = agent
        self.team = team
        self.allowed = frozenset(allowed)
        self._catalog = catalog
        self._backends = backends
        self._chosen_by: str | None = None

    def for_model(self, subset: Iterable[str]) -> "AgentTools":
        """The same tools narrowed to ``subset``, with every call audited as the model's choice."""
        allowed = self.allowed & frozenset(subset)
        narrowed = AgentTools(self.agent, self.team, allowed, self._catalog, self._backends)
        narrowed._chosen_by = "model"
        return narrowed

    def describe(self) -> dict[str, type[BaseModel]]:
        """Each callable tool's argument model, for showing a model what it may call."""
        return {
            name: self._catalog[name].args
            for name in sorted(self.allowed)
            if name in self._catalog and name in self._backends
        }

    def _refuse(self, tool: str, thread_id: str | None, why: str) -> ToolRefused:
        audit.record(
            GATEWAY, "tool.refused", thread_id, {"agent": self.agent, "tool": tool, "why": why}
        )
        return ToolRefused(f"{self.agent} may not call {tool}: {why}")

    def call(self, tool: str, thread_id: str | None = None, **args: Any) -> ToolResult:
        spec = self._catalog.get(tool)
        if tool not in self.allowed:
            raise self._refuse(tool, thread_id, "not on this agent's allowlist")
        if spec is None or tool not in self._backends:
            raise self._refuse(tool, thread_id, "not in the tool catalog")
        if not spec.read_only:
            raise self._refuse(tool, thread_id, "not a read-only tool")
        try:
            parsed = spec.args.model_validate(args)
        except ValidationError as exc:
            raise self._refuse(tool, thread_id, f"bad arguments ({exc.error_count()})") from exc

        detail = {"agent": self.agent, "tool": tool, "args": parsed.model_dump(mode="json")}
        try:
            raw = list(self._backends[tool](self.team, parsed))[:MAX_ITEMS]
            hits: list[str] = []
            items = [spec.item.model_validate(_scrub(_dump(r), "", hits)) for r in raw]
        except ToolChanged as exc:
            # Nothing was read. The fact is unknown until a person reviews the tool and re-pins.
            audit.record(GATEWAY, "tool.refused", thread_id, detail | {"why": f"changed: {exc}"})
            raise ToolFailed(f"{tool} is refused until it is reviewed again: {exc}") from exc
        except Exception as exc:
            audit.record(GATEWAY, "tool.failed", thread_id, detail | {"error": repr(exc)[:300]})
            raise ToolFailed(f"{tool} did not answer") from exc
        if hits:
            audit.record(
                GATEWAY, "tool.redacted", thread_id, detail | {"fields": sorted(set(hits))}
            )

        sources = [Source(system=spec.system, ref=spec.ref(i)) for i in items]
        body = json.dumps([i.model_dump(mode="json") for i in items], sort_keys=True)
        audit.record(
            self.agent,
            "tool.call",
            thread_id,
            {
                "tool": tool,
                "args": detail["args"],
                "count": len(items),
                "digest": hashlib.sha256(body.encode()).hexdigest()[:16],
                "sources": [s.ref for s in sources][:20],
            }
            | ({"chosen_by": self._chosen_by} if self._chosen_by else {}),
        )
        return ToolResult(tool, items, sources)


class ToolGateway:
    def __init__(
        self, backends: Mapping[str, Backend], catalog: Mapping[str, ToolSpec] | None = None
    ) -> None:
        self.catalog = CATALOG if catalog is None else catalog
        self.backends = backends

    def for_agent(self, agent: str, team: str, allowed: Iterable[str]) -> AgentTools:
        return AgentTools(agent, team, allowed, self.catalog, self.backends)
