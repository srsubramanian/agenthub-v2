"""Which agent wakes for which event, and on which thread.

The single list of event routes, built from the agent specs (``teamhub_agents/specs``).
``triggers.py`` adds the schedules, and infra generates the EventBridge rules from
:func:`event_patterns`, so code and infra cannot drift.

A route is pure: it looks only at the event. Adapters at the edge do the lookups (for example
which change ticket ships from a branch) and put the answer in the event (``data.change_id``).
"""

from dataclasses import dataclass

from teamhub_shared.events import EVENT_SOURCE
from teamhub_shared.models import AgentName, EventType, HubEvent

from teamhub_agents.spec import Route
from teamhub_agents.specs import SPECS


@dataclass(frozen=True)
class Wake:
    agent: AgentName
    thread_id: str
    route: str


ROUTES: list[Route] = [r for s in SPECS for r in s.routes] + [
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
