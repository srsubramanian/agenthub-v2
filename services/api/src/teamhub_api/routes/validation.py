"""Prod validation: the Playwright suite posts results here; the hub turns them into cards.

See ``docs/prod-validation.md``. The suite runs outside AWS (login needs an emailed OTP), so results
arrive over HTTPS from the machine that ran it. Until the hub runner signs in with SSO, a shared
ingest token (``TEAMHUB_VALIDATION_INGEST_TOKEN``) stands in for the machine's identity.
"""

import hmac
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import RedirectResponse
from teamhub_shared import audit
from teamhub_shared.config import Settings, get_settings
from teamhub_shared.models import (
    Card,
    PresignedUpload,
    UploadGrant,
    UploadRequest,
    ValidationResult,
    ValidationRun,
    ValidationSchedule,
)
from teamhub_shared.validation import (
    AGENT,
    card_id_for,
    due_slots,
    match_slot,
    missed_card,
    slot_thread,
    validation_card,
    validation_thread,
)

from teamhub_api.artifacts import ArtifactStore, get_artifacts, upload_expiry
from teamhub_api.deps import StoreDep, UserDep

router = APIRouter(prefix="/v1/validation", tags=["validation"])


SettingsDep = Annotated[Settings, Depends(get_settings)]


def ingest_identity(
    settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> str:
    """Checks the reporter's bearer token when one is configured."""
    token = settings.validation_ingest_token
    if token is None:
        if settings.env != "local":
            raise HTTPException(503, "results are refused until an ingest token is configured")
        return "reporter"
    expected = f"Bearer {token.get_secret_value()}"
    if authorization is None or not hmac.compare_digest(authorization, expected):
        raise HTTPException(401, "missing or wrong ingest token")
    return "reporter"


IngestDep = Annotated[str, Depends(ingest_identity)]
ArtifactsDep = Annotated[ArtifactStore | None, Depends(get_artifacts)]


def _team_prefix(settings: Settings, team: str, suite: str) -> str:
    return f"{settings.validation_artifacts_prefix}{team}/{suite}/"


@router.post("/uploads", response_model=UploadGrant, status_code=201)
async def create_upload(
    body: UploadRequest,
    caller: IngestDep,
    settings: SettingsDep,
    artifacts: ArtifactsDep,
) -> UploadGrant:
    """The suite asks where to put its screenshots, traces and report. Each file gets a presigned
    PUT URL, valid for minutes, bound to its key, type, size and encryption. No AWS credentials ever
    reach the machine."""
    if artifacts is None:
        raise HTTPException(503, "no artifact bucket configured")
    names = [f.name for f in body.files]
    if len(set(names)) != len(names):
        raise HTTPException(422, "file names must be unique within an upload")
    upload_id = f"up_{uuid4().hex[:12]}"
    prefix = (
        f"{_team_prefix(settings, body.team, body.suite)}{datetime.now(UTC):%Y/%m/%d}/{upload_id}/"
    )
    files = []
    for f in body.files:
        key = prefix + f.name
        url, headers = artifacts.presign_put(key, f.content_type, f.size)
        files.append(PresignedUpload(name=f.name, key=key, url=url, headers=headers))
    audit.record(
        caller,
        "validation.upload_granted",
        None,
        {"upload_id": upload_id, "suite": body.suite, "files": len(files)},
    )
    return UploadGrant(
        upload_id=upload_id, prefix=prefix, expires_at=upload_expiry(settings), files=files
    )


@router.get("/artifacts", response_class=RedirectResponse, status_code=307, response_model=None)
async def open_artifact(
    key: str, user: UserDep, settings: SettingsDep, artifacts: ArtifactsDep
) -> RedirectResponse:
    """Redirects to a fresh presigned GET (valid for minutes) for a screenshot, trace or report.
    Cards link here, never to S3 directly, so a link on a card never expires or leaks."""
    if artifacts is None:
        raise HTTPException(503, "no artifact bucket configured")
    if not key.startswith(settings.validation_artifacts_prefix) or ".." in key:
        raise HTTPException(404, "not a validation artifact")
    audit.record(user, "validation.artifact_opened", None, {"key": key})
    return RedirectResponse(artifacts.presign_get(key), status_code=307)


def _schedules(settings: Settings, team: str, suite: str | None = None) -> list[ValidationSchedule]:
    return [
        s
        for s in settings.validation_schedules
        if s.team == team and (suite is None or s.suite == suite)
    ]


@router.post("/results", response_model=ValidationRun, status_code=201)
async def post_result(
    result: ValidationResult, store: StoreDep, caller: IngestDep, settings: SettingsDep
) -> ValidationRun:
    """The suite's reporter posts one run. Stored append-only; the run's card is posted or replaced
    (a late result replaces a "didn't run" card for the same slot)."""
    allowed = _team_prefix(settings, result.team, result.suite)
    if any(not k.startswith(allowed) for k in result.artifact_keys()):
        raise HTTPException(422, f"artifact keys must come from an upload grant under {allowed}")
    schedules = _schedules(settings, result.team, result.suite)
    slot = match_slot(result, schedules)
    thread = validation_thread(result, slot)
    run = ValidationRun(
        thread_id=thread,
        status=result.status,
        result=result,
        submitted_by=f"{caller}:{result.machine}",
        card_id=card_id_for(result.team, thread, result.suite),
    )
    await store.add_validation_run(run)
    card = validation_card(run, schedules[0] if schedules else None, slot)
    audit.record(
        run.submitted_by,
        "validation.result",
        thread,
        {
            "run_id": run.id,
            "suite": result.suite,
            "suite_version": result.suite_version,
            "status": run.status.value,
            "total": result.total,
            "failed": result.failed,
            "flaky": result.flaky,
            "artifacts": len(result.artifact_keys()),
        },
    )
    audit.record(AGENT, "card.post", thread, {"card_id": card.id, "urgency": card.urgency})
    await store.save_card(card, author=str(AGENT), change="validation.result")
    return run


@router.get("/runs", response_model=list[ValidationRun])
async def list_runs(
    team: str, store: StoreDep, suite: str | None = None, limit: int = 50
) -> list[ValidationRun]:
    """Recent runs, newest first."""
    return await store.list_validation_runs(team, suite, limit=min(max(limit, 1), 200))


@router.post("/check-missed", response_model=list[Card])
async def check_missed(
    team: str, store: StoreDep, settings: SettingsDep, now: datetime | None = None
) -> list[Card]:
    """Internal, called on a schedule (EventBridge): posts a "didn't run" card for each expected run
    in the last 24 hours that never reported. Idempotent. ``now`` is for replays and tests."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    posted: list[Card] = []
    for schedule in _schedules(settings, team):
        runs = await store.list_validation_runs(team, schedule.suite, limit=200)
        reported = {r.thread_id for r in runs}
        for slot in due_slots(schedule, now):
            thread = slot_thread(schedule.suite, slot)
            card_id = card_id_for(team, thread, schedule.suite)
            if thread in reported or await store.get_card(card_id) is not None:
                continue
            card = missed_card(schedule, slot)
            audit.record(
                AGENT,
                "validation.missed",
                thread,
                {"suite": schedule.suite, "slot": slot.isoformat(), "card_id": card.id},
            )
            posted.append(
                await store.save_card(card, author=str(AGENT), change="validation.missed")
            )
    return posted
