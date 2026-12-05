"""Briefing: the team's morning and evening summary card. Read-only, cards only."""

from teamhub_shared.models import AgentName, CardKind

from teamhub_agents.graphs import briefing
from teamhub_agents.spec import AgentSpec

SPEC = AgentSpec(
    name=AgentName.briefing,
    kind="specialist",
    version="1.0.0",
    status="live",
    thread_kind="briefing",
    build=briefing.build_graph,
    # Local 08:00 and 17:00 on weekdays; set the time zone in infra.
    schedules=("cron(0 8 ? * MON-FRI *)", "cron(0 17 ? * MON-FRI *)"),
    tools=("change.upcoming", "ci.recent_runs", "alerts.open"),
    card_kinds=(CardKind.briefing,),
    areas=(None,),  # the briefing sits above the areas
    prompt="card_wording.md",
    eval="briefing.yaml",
)
