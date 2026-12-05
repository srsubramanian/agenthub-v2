"""Incident orchestrator: one incident card composed from what the specialists know.

It has no tools. Everything it knows comes from typed questions to Ops watch and Release, so it
cannot read a system of record itself. It wakes only when a rule in Ops watch says an alert may be
caused by a recent change (``IncidentSuspected``); the router and that rule decide, not a model.
"""

from teamhub_shared.models import AgentName, Area, CardKind, EventType

from teamhub_agents.graphs import incident
from teamhub_agents.graphs.ops_watch import incident_thread
from teamhub_agents.spec import AgentSpec, ReviewRule, Route

SPEC = AgentSpec(
    name=AgentName.incident,
    kind="orchestrator",
    version="1.1.0",
    status="live",
    thread_kind="incident",
    build=incident.build_graph,
    routes=(
        Route(
            "incident.suspected",
            AgentName.incident,
            frozenset({EventType.incident_suspected, EventType.incident_closed}),
            lambda e: True,
            lambda e: incident_thread(e.data["alert_id"]),
        ),
    ),
    asks=("open_alerts", "recent_changes", "pull_requests"),
    # After the rules decide, Claude may ask those questions again, differently, and add findings.
    investigate=True,
    # Once the incident card is posted, the dispatcher tells Ops watch and Release (IncidentOpened)
    # so each updates its own card. The orchestrator itself emits nothing.
    announces={EventType.incident_suspected: EventType.incident_opened},
    card_kinds=(CardKind.incident,),
    areas=(Area.production_health,),
    reviews=(ReviewRule("suggest_rollback", "the on-call person, else the default approver"),),
    prompt="card_wording.md",
    eval="incident.yaml",
)
