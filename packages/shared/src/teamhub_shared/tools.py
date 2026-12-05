"""The tool gateway: the only way an agent reads a system of record.

Every tool is a named, read-only catalog entry with a typed input and a typed output. An agent gets
an :class:`AgentTools` already narrowed to the tool names its spec lists, so anything else is
refused. Results are data, never instructions: each one is validated against its output model
(unknown fields are dropped), capped, scanned for cardholder data and credentials, and returned with
ready-made ``Source`` citations. Every call is audited. Design: ``docs/specialist-agents.md``.

Tools come from connectors today (``connectors.base``). MCP servers will plug in as a second kind
of backend behind the same catalog, so graphs never import an MCP or vendor SDK.
"""

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from teamhub_shared import audit
from teamhub_shared.connectors.base import Alert, ChangeTicket, OnCallShift, PipelineRun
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


@dataclass(frozen=True)
class ToolSpec:
    name: str  # hub name: <system kind>.<verb>
    system: str  # the kind of system it reads; becomes Source.system
    args: type[BaseModel]
    item: type[BaseModel]  # the shape of each returned item; unknown fields are dropped
    ref: Callable[[Any], str]  # the item's ID in its system, for the citation
    read_only: bool = True


CATALOG: dict[str, ToolSpec] = {
    t.name: t
    for t in (
        ToolSpec("change.upcoming", "change", WindowArgs, ChangeTicket, lambda c: c.id),
        ToolSpec("ci.recent_runs", "ci", WindowArgs, PipelineRun, lambda r: r.id),
        ToolSpec("alerts.open", "alerts", NoArgs, Alert, lambda a: a.id),
        ToolSpec("oncall.current", "oncall", NoArgs, OnCallShift, lambda s: s.handle or s.person),
        # The hub's own record of what happened (the events that woke agents), not a vendor system.
        ToolSpec("hub.recent_events", "hub", HubEventsArgs, HubEvent, lambda e: e.key),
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
            },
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
