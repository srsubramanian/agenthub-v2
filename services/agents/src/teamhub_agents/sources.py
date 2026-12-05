"""Where the worker's events come from.

- :class:`ApiPullSource` (local): long-polls the API's ``/v1/events/pull``. The API's store is the
  queue; each event is handed out once.
- :class:`SqsSource` (production): EventBridge rules (``routing.event_patterns()``) deliver to one
  SQS queue; the message body is the EventBridge envelope. A message is deleted only after it was
  handled, so a crash means redelivery, and the wake ledger makes that harmless.
"""

import json
import logging
from collections.abc import Callable
from typing import Any, Protocol

import httpx
from teamhub_shared.events import from_eventbridge
from teamhub_shared.models import HubEvent

log = logging.getLogger(__name__)

Handler = Callable[[HubEvent], Any]


class EventSource(Protocol):
    def poll(self, handle: Handler) -> int:
        """Wait for events, hand each to ``handle``, return how many were handled."""
        ...


class ApiPullSource:
    def __init__(self, base_url: str, wait: float = 20, client: httpx.Client | None = None) -> None:
        self.url = f"{base_url.rstrip('/')}/v1/events/pull"
        self.wait = wait
        self.client = client or httpx.Client(timeout=wait + 10)

    def poll(self, handle: Handler) -> int:
        res = self.client.get(self.url, params={"wait": self.wait})
        res.raise_for_status()
        events = [HubEvent.model_validate(e) for e in res.json()]
        for event in events:
            try:
                handle(event)
            except Exception:  # noqa: BLE001 - one bad event must not stop the listener
                log.exception("event %s failed", event.key)
        return len(events)


class SqsSource:
    """Needs boto3 (``teamhub-agents[aws]``). The queue's redrive policy sends poison messages to
    a dead-letter queue after a few receives."""

    def __init__(self, queue_url: str, region: str, client: Any | None = None) -> None:
        if client is None:
            import boto3  # noqa: PLC0415 - optional dependency

            client = boto3.client("sqs", region_name=region)
        self.client = client
        self.queue_url = queue_url

    def poll(self, handle: Handler) -> int:
        out = self.client.receive_message(
            QueueUrl=self.queue_url, MaxNumberOfMessages=10, WaitTimeSeconds=20
        )
        messages = out.get("Messages", [])
        for msg in messages:
            try:
                handle(from_eventbridge(json.loads(msg["Body"])))
            except Exception:  # noqa: BLE001 - leave it on the queue for redelivery
                log.exception("message %s failed; it will be redelivered", msg.get("MessageId"))
                continue
            self.client.delete_message(QueueUrl=self.queue_url, ReceiptHandle=msg["ReceiptHandle"])
        return len(messages)
