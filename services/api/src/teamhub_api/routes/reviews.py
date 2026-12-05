from typing import Annotated

from fastapi import APIRouter, Header
from pydantic import BaseModel
from teamhub_shared import audit
from teamhub_shared.models import ReviewDecision

router = APIRouter(prefix="/v1/reviews", tags=["reviews"])


class DecisionAccepted(BaseModel):
    thread_id: str
    decision: str
    status: str = "queued"


@router.post("/{thread_id}/decision", response_model=DecisionAccepted, status_code=202)
async def decide(
    thread_id: str,
    body: ReviewDecision,
    x_teamhub_user: Annotated[str, Header()] = "anonymous",
) -> DecisionAccepted:
    """Record an approver's decision. The worker resumes the paused run with Command(resume=...).

    TODO: check the caller is the named approver for this review; enqueue the resume (EventBridge).
    """
    audit.record(x_teamhub_user, f"review.{body.decision}", thread_id, body.model_dump())
    return DecisionAccepted(thread_id=thread_id, decision=body.decision)
