"""Ops watch: one alert becomes one card: how bad, who is on call, what changed just before."""

from teamhub_shared.models import AgentName, Area, CardKind, EventType

from teamhub_agents.graphs import ops_watch
from teamhub_agents.spec import AgentSpec, Route

SPEC = AgentSpec(
    name=AgentName.ops_watch,
    kind="specialist",
    version="1.0.0",
    status="live",
    thread_kind="alert",
    build=ops_watch.build_graph,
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
    # It does not read CI or change tickets itself: it asks Release what changed.
    tools=("alerts.open", "oncall.current"),
    asks=("recent_changes",),
    card_kinds=(CardKind.incident,),
    areas=(Area.production_health,),
    prompt="card_wording.md",
    eval="ops_watch.yaml",
)
