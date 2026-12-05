"""Ops watch: one alert becomes one card: how bad, who is on call, what changed just before."""

from teamhub_shared.models import AgentName, Area, CardKind, EventType

from teamhub_agents.graphs import ops_watch
from teamhub_agents.spec import AgentSpec, Route

SPEC = AgentSpec(
    name=AgentName.ops_watch,
    kind="specialist",
    version="1.2.0",
    status="live",
    thread_kind="alert",
    build=ops_watch.build_graph,
    routes=(
        # One thread per alert until an incident exists.
        Route(
            "ops_watch.alerts",
            AgentName.ops_watch,
            # IncidentOpened: the incident card is up, so this agent folds its own alert card.
            frozenset({EventType.alert_fired, EventType.alert_resolved, EventType.incident_opened}),
            lambda e: True,
            lambda e: e.data["alert_id"],
        ),
    ),
    # It does not read CI or change tickets itself: it asks Release what changed.
    tools=("alerts.open", "oncall.current", "hub.recent_events"),
    asks=("recent_changes",),
    # After the rules decide, Claude may look at other open alerts and recent outside events.
    investigate=True,
    investigate_tools=("alerts.open", "hub.recent_events"),
    answers={"open_alerts": ops_watch.answer_open_alerts},
    # A rule in decide hands a serious alert with a recent change to the incident orchestrator.
    emits=(EventType.incident_suspected, EventType.incident_closed),
    card_kinds=(CardKind.incident,),
    areas=(Area.production_health,),
    prompt="card_wording.md",
    eval="ops_watch.yaml",
)
