"""Release: watches one change from ticket to production and drafts a hold when a gate is red."""

from teamhub_shared.models import AgentName, Area, CardKind, EventType, HubEvent

from teamhub_agents.graphs import release
from teamhub_agents.spec import AgentSpec, ReviewRule, Route


def _has_change(e: HubEvent) -> bool:
    return bool(e.change_id())


SPEC = AgentSpec(
    name=AgentName.release,
    kind="specialist",
    version="1.3.0",
    status="live",
    thread_kind="change",
    build=release.build_graph,
    routes=(
        # Anything that moves a change towards (or away from) production.
        Route(
            "release.change-signals",
            AgentName.release,
            frozenset(
                {
                    EventType.build_failed,
                    EventType.build_passed,
                    EventType.test_run_finished,
                    EventType.deploy_finished,
                    EventType.ticket_moved,
                    # An incident names this change as a possible cause: the card links to it.
                    EventType.incident_opened,
                    EventType.incident_closed,
                }
            ),
            _has_change,
            lambda e: e.data["change_id"],
        ),
    ),
    schedules=("rate(1 hour)",),  # release days only; filtered in worker
    # scm.* is served by an MCP server; Release reads it only to answer other agents.
    tools=("change.upcoming", "ci.recent_runs", "hub.recent_events", "scm.list_pull_requests"),
    answers={
        "recent_changes": release.answer_recent_changes,
        "pull_requests": release.answer_pull_requests,
    },
    card_kinds=(CardKind.release_slipping, CardKind.go_no_go, CardKind.live_window),
    areas=(Area.changes,),
    reviews=(ReviewRule("hold_release", "the change's approver, else the default approver"),),
    prompt="card_wording.md",
    eval="release.yaml",
)
