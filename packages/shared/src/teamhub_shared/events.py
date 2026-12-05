"""The event layer: one normalised event shape, and the bus that carries it.

Systems of record (CI/CD, the change system, alerting, Jira, test runs) say what happened in their
own words. An adapter at the edge turns each into a :class:`HubEvent`, so agents never see vendor
payloads and swapping a system of record touches one adapter. Design: ``docs/event-layer.md``.

- ``HubEvent.key`` (``source:raw_id``) is the idempotency key. The API stores each key once, and
  the worker records each (key, agent) wake once, so a replayed event wakes nobody twice.
- ``HubEvent.ref`` is what the event is about (change ticket, incident, run). Routing turns it into
  a thread ID; see ``teamhub_agents.routing``.
- Buses: :class:`EventBridgeBus` in production (bus ``teamhub``, source ``teamhub.events``, the
  event type as ``detail-type``), and :class:`MemoryBus` in tests. Locally the API's store is the
  queue and the worker pulls from it (``/v1/events/pull``).
"""

import json
from typing import Any, Protocol

# The models cross process boundaries, so they live in models.py; re-exported here for callers.
from teamhub_shared.models import (
    DATA_MODELS,
    AlertData,
    BuildData,
    DeployData,
    EventAccepted,
    EventType,
    HubEvent,
    ReviewDecidedData,
    TestRunData,
    TicketData,
)

__all__ = [
    "DATA_MODELS",
    "EVENT_SOURCE",
    "AlertData",
    "BuildData",
    "DeployData",
    "EventAccepted",
    "EventBridgeBus",
    "EventBus",
    "EventType",
    "HubEvent",
    "MemoryBus",
    "ReviewDecidedData",
    "TestRunData",
    "TicketData",
    "eventbridge_entry",
    "from_eventbridge",
]

EVENT_SOURCE = "teamhub.events"  # EventBridge "source" for normalised hub events


# --- buses ----------------------------------------------------------------------------------------


class EventBus(Protocol):
    def publish(self, event: HubEvent) -> None: ...


class MemoryBus:
    """Tests: keeps what was published."""

    def __init__(self) -> None:
        self.published: list[HubEvent] = []

    def publish(self, event: HubEvent) -> None:
        self.published.append(event)


def eventbridge_entry(event: HubEvent, bus_name: str) -> dict[str, Any]:
    """One PutEvents entry. Rules match on ``source`` and ``detail-type`` (see routing.py)."""
    return {
        "Source": EVENT_SOURCE,
        "DetailType": event.type.value,
        "Detail": json.dumps(event.model_dump(mode="json")),
        "EventBusName": bus_name,
        "Time": event.occurred_at,
        "Resources": [],
    }


def from_eventbridge(envelope: dict[str, Any]) -> HubEvent:
    """An EventBridge envelope (as an SQS message body or a RunTask input) back to a HubEvent."""
    if envelope.get("source") != EVENT_SOURCE:
        raise ValueError(f"not a hub event: source={envelope.get('source')!r}")
    return HubEvent.model_validate(envelope["detail"])


class EventBridgeBus:
    """Production: PutEvents to the ``teamhub`` bus. Needs boto3 (the ``aws`` extra)."""

    def __init__(self, bus_name: str, region: str, client: Any | None = None) -> None:
        if client is None:
            import boto3  # noqa: PLC0415 - optional dependency

            client = boto3.client("events", region_name=region)
        self.client = client
        self.bus_name = bus_name

    def publish(self, event: HubEvent) -> None:
        out = self.client.put_events(Entries=[eventbridge_entry(event, self.bus_name)])
        if out.get("FailedEntryCount"):
            raise RuntimeError(f"EventBridge refused {event.key}: {out['Entries'][0]}")
