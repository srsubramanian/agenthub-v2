"""Accepting hub events: store once per key, then hand to the bus.

- ``local`` (default, env=local only): the store is the queue; the worker pulls from
  ``/v1/events/pull``.
- ``eventbridge``: PutEvents to the ``teamhub`` bus; EventBridge rules feed the worker's SQS queue.
"""

import asyncio
import logging

from teamhub_shared import audit
from teamhub_shared.config import Settings
from teamhub_shared.events import EventAccepted, EventBridgeBus, EventBus, HubEvent

from teamhub_api.store import Store

log = logging.getLogger(__name__)


class EventPublisher:
    def __init__(self, bus: EventBus | None) -> None:
        self.bus = bus  # None = local: the store is the queue

    @classmethod
    def from_settings(cls, settings: Settings) -> "EventPublisher":
        if settings.event_bus == "eventbridge":
            return cls(EventBridgeBus(settings.event_bus_name, settings.aws_region))
        if settings.event_bus != "local":
            raise ValueError(f"unknown TEAMHUB_EVENT_BUS {settings.event_bus!r}")
        return cls(None)

    @property
    def local(self) -> bool:
        return self.bus is None

    async def accept(self, store: Store, event: HubEvent, actor: str) -> EventAccepted:
        """Store the event once; publish it only the first time its key is seen."""
        new = await store.add_hub_event(event, delivered=not self.local)
        detail = {"key": event.key, "type": event.type.value, "source": event.source}
        if not new:
            audit.record(actor, "event.duplicate", event.ref, detail)
            return EventAccepted(key=event.key, duplicate=True)
        if self.bus is not None:
            try:
                await asyncio.to_thread(self.bus.publish, event)
            except Exception:
                await store.forget_hub_event(event.key)
                raise
        else:
            store.new_events.set()
        audit.record(actor, "event.received", event.ref, detail)
        await store.broadcast_hub_event(event)
        return EventAccepted(key=event.key, duplicate=False)
