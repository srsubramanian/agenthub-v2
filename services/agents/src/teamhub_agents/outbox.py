"""Where a run's results go: cards to the canvas, reviews to the approver's inbox.

Locally (and for now in every environment) the worker posts to the API's internal endpoints; the
API stores, versions and broadcasts. Nothing here touches a system of record.
"""

from typing import Protocol

import httpx
from teamhub_shared.models import AgentName, AgentReview, Card


class Outbox(Protocol):
    def post_card(self, card: Card) -> None: ...

    def request_review(self, thread_id: str, review: AgentReview) -> None: ...

    def withdraw_review(self, agent: AgentName, thread_id: str) -> None: ...


class ApiOutbox:
    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        self.base = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=10)

    def post_card(self, card: Card) -> None:
        self.client.post(
            f"{self.base}/v1/cards", json=card.model_dump(mode="json")
        ).raise_for_status()

    def request_review(self, thread_id: str, review: AgentReview) -> None:
        self.client.put(
            f"{self.base}/v1/reviews/{thread_id}/request", json=review.model_dump(mode="json")
        ).raise_for_status()

    def withdraw_review(self, agent: AgentName, thread_id: str) -> None:
        self.client.delete(
            f"{self.base}/v1/reviews/{thread_id}/request", params={"agent": agent.value}
        ).raise_for_status()


class MemoryOutbox:
    """Tests, and ``worker --event`` without ``--post-to``."""

    def __init__(self) -> None:
        self.cards: list[Card] = []
        self.reviews: dict[str, AgentReview] = {}
        self.withdrawn: list[str] = []

    def post_card(self, card: Card) -> None:
        self.cards.append(card)

    def request_review(self, thread_id: str, review: AgentReview) -> None:
        self.reviews[thread_id] = review

    def withdraw_review(self, agent: AgentName, thread_id: str) -> None:
        current = self.reviews.get(thread_id)
        if current is not None and current.agent == agent:  # only its own, as the API does
            del self.reviews[thread_id]
            self.withdrawn.append(thread_id)
