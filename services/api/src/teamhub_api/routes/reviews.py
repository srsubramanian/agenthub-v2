from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from teamhub_shared import audit
from teamhub_shared.models import ReviewDecision

from teamhub_api.deps import AssistantDep, StoreDep, UserDep

router = APIRouter(prefix="/v1/reviews", tags=["reviews"])

OUTCOME = {"approve": "approved", "edit": "approved_with_edits", "reject": "rejected"}


class DecisionAccepted(BaseModel):
    thread_id: str
    decision: str
    status: str = "queued"


@router.post("/{thread_id}/decision", response_model=DecisionAccepted, status_code=202)
async def decide(
    thread_id: str, body: ReviewDecision, store: StoreDep, assistant: AssistantDep, user: UserDep
) -> DecisionAccepted:
    """Record an approver's decision and resume the paused run.

    Reviews raised from the canvas assistant resume here, in the API's own LangGraph run. Agent
    worker reviews are resumed by the worker (TODO: enqueue via EventBridge). Executing an approved
    action belongs to a separate executor with its own permissions; it is not wired yet, so an
    approval is recorded and nothing outside the hub changes.
    """
    item = await store.open_review(thread_id)
    if item is not None and item.agent == "assistant":
        if user != item.approver:
            raise HTTPException(403, f"only {item.approver} can decide this review")
        decision = body.model_copy(update={"reviewer": user})
        await assistant.resume(item.payload["run_thread_id"], decision)
        await store.set_inbox_status(item.id, OUTCOME[decision.decision])
        audit.record(user, f"review.{decision.decision}", thread_id, decision.model_dump())
        return DecisionAccepted(
            thread_id=thread_id, decision=decision.decision, status=OUTCOME[decision.decision]
        )
    audit.record(user, f"review.{body.decision}", thread_id, body.model_dump())
    return DecisionAccepted(thread_id=thread_id, decision=body.decision)
