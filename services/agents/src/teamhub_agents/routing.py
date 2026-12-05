"""Which agent wakes for which event, and on which thread.

The single list of event routes. ``triggers.py`` adds the schedules, and infra generates the
EventBridge rules from :func:`event_patterns`, so code and infra cannot drift.

A route is pure: it looks only at the event. Adapters at the edge do the lookups (for example
which change ticket ships from a branch) and put the answer in the event (``data.change_id``).
"""

from collections.abc import Callable
from dataclasses import dataclass

from teamhub_shared.events import EVENT_SOURCE
from teamhub_shared.models import AgentName, EventType, HubEvent


@dataclass(frozen=True)
class Route:
    name: str
    agent: AgentName | None  # None: the event names the agent (ReviewDecided)
    types: frozenset[EventType]
    when: Callable[[HubEvent], bool]
    thread: Callable[[HubEvent], str]  # meaningful: change ticket, incident or run ID


@dataclass(frozen=True)
class Wake:
    agent: AgentName
    thread_id: str
    route: str


def _has_change(e: HubEvent) -> bool:
    return bool(e.change_id())


def _change(e: HubEvent) -> str:
    return e.data["change_id"]


ROUTES: list[Route] = [
    # Release: anything that moves a change towards (or away from) production.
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
            }
        ),
        _has_change,
        _change,
    ),
    # Quality (phase 2, not enabled yet): builds and tests that no change claims.
    Route(
        "quality.unlinked-runs",
        AgentName.quality,
        frozenset({EventType.build_failed, EventType.test_run_finished}),
        lambda e: not _has_change(e),
        lambda e: e.data["run_id"],
    ),
    # Ops watch (phase 2, not enabled yet): one thread per alert until an incident exists.
    Route(
        "ops_watch.alerts",
        AgentName.ops_watch,
        frozenset({EventType.alert_fired, EventType.alert_resolved}),
        lambda e: True,
        lambda e: e.data["alert_id"],
    ),
    # An approver decided a review: back to the agent that asked, on the same thread.
    Route(
        "review.decided",
        None,
        frozenset({EventType.review_decided}),
        lambda e: True,
        lambda e: e.ref,
    ),
]


def route(event: HubEvent) -> list[Wake]:
    wakes = []
    for r in ROUTES:
        if event.type in r.types and r.when(event):
            agent = r.agent or AgentName(event.data["agent"])
            wakes.append(Wake(agent, r.thread(event), r.name))
    return wakes


def event_patterns() -> dict[str, dict]:
    """One EventBridge rule per route: name -> event pattern. Infra points each at the worker's
    SQS queue. Coarse on purpose: rules match source and detail-type; the worker applies ``when``.
    """
    return {
        r.name: {"source": [EVENT_SOURCE], "detail-type": sorted(t.value for t in r.types)}
        for r in ROUTES
    }
