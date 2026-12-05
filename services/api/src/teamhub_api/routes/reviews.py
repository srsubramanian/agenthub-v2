from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from teamhub_shared import audit
from teamhub_shared.models import (
    AgentName,
    AgentReview,
    EventType,
    HubEvent,
    InboxItem,
    InboxKind,
    ReviewDecision,
)

from teamhub_api.deps import AssistantDep, PublisherDep, StoreDep, UserDep

router = APIRouter(prefix="/v1/reviews", tags=["reviews"])

OUTCOME = {"approve": "approved", "edit": "approved_with_edits", "reject": "rejected"}


class DecisionAccepted(BaseModel):
    thread_id: str
    decision: str
    status: str = "queued"


class ReviewWithdrawn(BaseModel):
    thread_id: str
    withdrawn: bool


@router.post("/{thread_id}/decision", response_model=DecisionAccepted, status_code=202)
async def decide(
    thread_id: str,
    body: ReviewDecision,
    store: StoreDep,
    assistant: AssistantDep,
    publisher: PublisherDep,
    user: UserDep,
) -> DecisionAccepted:
    """Record an approver's decision and resume the paused run.

    Reviews raised from the canvas assistant resume here, in the API's own LangGraph run. Agent
    worker reviews resume in the worker: the decision goes out as a ``ReviewDecided`` event on the
    event bus, routed back to the agent that asked. Executing an approved action belongs to a
    separate executor with its own permissions; it is not wired yet, so an approval is recorded and
    nothing outside the hub changes.
    """
    item = await store.open_review(thread_id)
    if item is not None:
        if user != item.approver:
            raise HTTPException(403, f"only {item.approver} can decide this review")
        decision = body.model_copy(update={"reviewer": user})
        status = OUTCOME[decision.decision]
        if item.agent == AgentName.assistant:
            await assistant.resume(item.payload["run_thread_id"], decision)
        else:
            await publisher.accept(store, _decided_event(item, decision), user)
        await store.set_inbox_status(item.id, status)
        audit.record(user, f"review.{decision.decision}", thread_id, decision.model_dump())
        return DecisionAccepted(thread_id=thread_id, decision=decision.decision, status=status)
    audit.record(user, f"review.{body.decision}", thread_id, body.model_dump())
    return DecisionAccepted(thread_id=thread_id, decision=body.decision)


def _decided_event(item: InboxItem, decision: ReviewDecision) -> HubEvent:
    return HubEvent(
        type=EventType.review_decided,
        source="hub",
        raw_id=f"{item.id}:decision",  # one decision per review item
        team=item.payload.get("team", "unknown"),
        ref=item.thread_id,
        occurred_at=datetime.now(UTC),
        data={
            "agent": item.agent,
            "review_id": item.id,
            "action": item.payload.get("action", "unknown"),
            "decision": decision.decision,
            "reviewer": decision.reviewer,
            "draft": item.payload.get("draft"),
            "comment": decision.comment,
            "edited_draft": decision.edited_draft,
        },
    )


@router.put("/{thread_id}/request", response_model=InboxItem)
async def request_review(thread_id: str, body: AgentReview, store: StoreDep) -> InboxItem:
    """Internal: an agent worker's run paused for review; put it in the approver's inbox.

    One open review per thread. The same request again is a no-op; a different one (a newer run of
    the same thread drafted something else) supersedes the open one.
    """
    req = body.request
    payload = req.model_dump() | {"team": body.team}
    current = await store.open_review(thread_id)
    if current is not None and current.agent == body.agent and current.payload == payload:
        return current
    if current is not None:
        await store.set_inbox_status(current.id, "superseded")
    item = await store.add_inbox(
        InboxItem(
            person=req.approver,
            agent=body.agent,
            thread_id=thread_id,
            kind=InboxKind.review,
            title=(body.title or f"{req.action.replace('_', ' ').capitalize()}: {req.reason}")[
                :200
            ],
            payload=payload,
            approver=req.approver,
        )
    )
    audit.record(
        body.agent,
        "review.requested",
        thread_id,
        {
            "action": req.action,
            "approver": req.approver,
            "approver_role": req.approver_role,
            "inbox_id": item.id,
        },
    )
    await store.notify_review(body.team, "review.requested", item)
    return item


@router.delete("/{thread_id}/request", response_model=ReviewWithdrawn)
async def withdraw_review(thread_id: str, agent: AgentName, store: StoreDep) -> ReviewWithdrawn:
    """Internal: the agent's latest run no longer needs the review it asked for (e.g. main went
    green again), so the open request is withdrawn. Withdrawing nothing is fine."""
    current = await store.open_review(thread_id)
    if current is None or current.agent != agent:
        return ReviewWithdrawn(thread_id=thread_id, withdrawn=False)
    await store.set_inbox_status(current.id, "withdrawn")
    audit.record(agent, "review.withdrawn", thread_id, {"inbox_id": current.id})
    await store.notify_review(current.payload.get("team", ""), "review.withdrawn", current)
    return ReviewWithdrawn(thread_id=thread_id, withdrawn=True)
