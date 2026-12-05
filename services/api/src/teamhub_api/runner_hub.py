"""Runners connected to this API instance, and the requests sent to them.

A runner connects outbound to ``/v1/runner/ws`` and stays connected; the hub never reaches into a
laptop. This registry lives in one process. With more than one API instance, route requests through
Postgres LISTEN/NOTIFY or a queue (not needed for the local example).
"""

from pathlib import Path

from fastapi import WebSocket
from teamhub_shared.config import get_settings
from teamhub_shared.models import RunnerInfo, RunnerMessage, RunRequest
from teamhub_shared.runner import SkillRegistry


class RunnerHub:
    def __init__(self) -> None:
        self.sockets: dict[str, WebSocket] = {}  # owner -> socket (one runner per person here)
        self.info: dict[str, RunnerInfo] = {}
        self.requests: dict[str, RunRequest] = {}

    def connect(self, info: RunnerInfo, ws: WebSocket) -> None:
        self.sockets[info.owner] = ws
        self.info[info.owner] = info

    def disconnect(self, owner: str, ws: WebSocket) -> None:
        if self.sockets.get(owner) is ws:
            self.sockets.pop(owner, None)
            self.info.pop(owner, None)

    def runner_for(self, owner: str) -> RunnerInfo | None:
        return self.info.get(owner)

    async def send(self, owner: str, request: RunRequest) -> None:
        self.requests[request.id] = request
        msg = RunnerMessage(type="request", payload=request.model_dump(mode="json"))
        await self.sockets[owner].send_json(msg.model_dump(mode="json"))

    def clear(self) -> None:
        self.sockets.clear()
        self.info.clear()
        self.requests.clear()


_hub = RunnerHub()


def get_runner_hub() -> RunnerHub:
    return _hub


_registry: SkillRegistry | None = None


def get_skill_registry() -> SkillRegistry:
    """Loaded once from ``TEAMHUB_RUNNER_SKILLS_DIR``; restart the API after a registry change."""
    global _registry
    if _registry is None:
        _registry = SkillRegistry.load(Path(get_settings().runner_skills_dir))
    return _registry


def set_skill_registry(registry: SkillRegistry | None) -> None:
    global _registry
    _registry = registry
