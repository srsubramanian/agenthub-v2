"""Agents that are designed but have no graph yet. Their routes are kept so the audit log shows
what would have woken them (``wake.skipped``). See ``docs/specialist-agents.md`` for the order."""

from teamhub_shared.models import AgentName, EventType

from teamhub_agents.spec import AgentSpec, Route

QUALITY = AgentSpec(
    name=AgentName.quality,
    kind="specialist",
    version="0.0.0",
    status="off",
    thread_kind="run",
    routes=(
        # Builds and tests that no change claims.
        Route(
            "quality.unlinked-runs",
            AgentName.quality,
            frozenset({EventType.build_failed, EventType.test_run_finished}),
            lambda e: not e.change_id(),
            lambda e: e.data["run_id"],
        ),
    ),
)

OPS_WATCH = AgentSpec(
    name=AgentName.ops_watch,
    kind="specialist",
    version="0.0.0",
    status="off",
    thread_kind="alert",
    routes=(
        # One thread per alert until an incident exists.
        Route(
            "ops_watch.alerts",
            AgentName.ops_watch,
            frozenset({EventType.alert_fired, EventType.alert_resolved}),
            lambda e: True,
            lambda e: e.data["alert_id"],
        ),
    ),
)
