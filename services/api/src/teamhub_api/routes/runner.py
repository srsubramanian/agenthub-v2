"""Hub runner: ask your own laptop to run an allowlisted, read-only skill (docs/hub-runner.md).

1. The runner on a laptop connects **out** to ``/v1/runner/ws`` and says hello (who it acts for,
   which skills it has). Nothing connects in to the laptop.
2. A person asks for a skill (``POST /v1/runner/requests``). The hub checks the allowlist, sends the
   request to that person's runner and posts a "waiting for you to confirm" card.
3. The runner checks the allowlist again, asks the person in its own window, runs the skill and
   sends back an ack and a result. The card updates live. Every step is audited.
"""

import hmac
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from teamhub_shared import audit
from teamhub_shared.config import Settings, get_settings
from teamhub_shared.models import (
    NewRunRequest,
    RunAck,
    RunnerHello,
    RunnerInfo,
    RunnerMessage,
    RunOutcome,
    RunRequest,
    SkillVersionInfo,
)
from teamhub_shared.runner import (
    SkillRegistry,
    card_id_for,
    declined_card,
    outcome_card,
    run_thread,
    waiting_card,
)

from teamhub_api.deps import StoreDep, UserDep
from teamhub_api.runner_hub import RunnerHub, get_runner_hub, get_skill_registry
from teamhub_api.store import Store

router = APIRouter(prefix="/v1/runner", tags=["runner"])

HubDep = Annotated[RunnerHub, Depends(get_runner_hub)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
RegistryDep = Annotated[SkillRegistry, Depends(get_skill_registry)]


@router.get("/skills", response_model=list[SkillVersionInfo])
async def list_skills(registry: RegistryDep) -> list[SkillVersionInfo]:
    """Every runner skill version with its digest, which is the default and which are allowed."""
    return registry.catalog()


@router.get("/runners", response_model=list[RunnerInfo])
async def list_runners(hub: HubDep) -> list[RunnerInfo]:
    """Runners connected right now."""
    return list(hub.info.values())


@router.post("/requests", response_model=RunRequest, status_code=201)
async def ask_runner(
    body: NewRunRequest,
    user: UserDep,
    store: StoreDep,
    hub: HubDep,
    settings: SettingsDep,
    registry: RegistryDep,
) -> RunRequest:
    """Ask your own runner to run an allowlisted read-only skill. No version means the registry's
    default. The request pins the exact version and digest; your runner asks you before it runs."""
    try:
        bundle = registry.resolve(body.skill, body.version, body.inputs)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    info = hub.runner_for(user)
    if info is None:
        raise HTTPException(409, f"no runner is connected for {user}; start one with `make runner`")
    pinned = bundle.ref
    if pinned not in info.skills:
        raise HTTPException(
            409,
            f"{info.runner} does not hold {pinned.ref} with digest {pinned.digest[:19]}; "
            "update its skills and restart it",
        )
    thread = run_thread(body.skill, user, body.inputs)
    request = RunRequest(
        team=body.team,
        skill=pinned,
        inputs=body.inputs,
        requested_by=user,
        runner=info.runner,
        thread_id=thread,
        card_id=card_id_for(thread),
        expires_at=datetime.now(UTC) + timedelta(seconds=settings.runner_request_ttl_seconds),
    )
    audit.record(
        user,
        "runner.request",
        thread,
        {
            "request_id": request.id,
            "skill": pinned.ref,
            "digest": pinned.digest,
            "runner": info.runner,
            "defaulted": body.version is None,
        },
    )
    await hub.send(user, request)
    await store.save_card(waiting_card(request), author=user, change="runner.request")
    return request


@router.get("/requests/{request_id}", response_model=RunRequest)
async def get_request(request_id: str, hub: HubDep) -> RunRequest:
    request = hub.requests.get(request_id)
    if request is None:
        raise HTTPException(404, "request not found")
    return request


def _token_ok(ws: WebSocket, settings: Settings) -> bool:
    token = settings.runner_token
    if token is None:
        return settings.env == "local"
    given = ws.headers.get("authorization", "")
    return hmac.compare_digest(given, f"Bearer {token.get_secret_value()}")


async def _on_ack(store: Store, hub: HubDep, owner: str, ack: RunAck) -> None:
    request = hub.requests.get(ack.request_id)
    if request is None or request.requested_by != owner:
        return
    hub.requests[request.id] = request.model_copy(update={"status": ack.decision})
    audit.record(
        f"runner:{request.runner}",
        f"runner.{ack.decision}",
        request.thread_id,
        {"request_id": request.id, "reason": ack.reason},
    )
    if ack.decision != "confirmed":
        card = declined_card(request, ack.decision, ack.reason)
        await store.save_card(card, author=f"runner:{request.runner}", change="runner.declined")


async def _on_result(store: Store, hub: HubDep, owner: str, out: RunOutcome) -> None:
    request = hub.requests.get(out.request_id)
    if request is None or request.requested_by != owner or request.status != "confirmed":
        return  # results only count for requests the person confirmed
    if out.skill != request.skill:
        audit.record(
            f"runner:{request.runner}",
            "runner.skill_mismatch",
            request.thread_id,
            {"request_id": request.id, "asked": request.skill.ref, "ran": out.skill.ref},
        )
        return  # a result from a different version or digest than the one pinned is not trusted
    hub.requests[request.id] = request.model_copy(update={"status": "done"})
    audit.record(
        f"runner:{request.runner}",
        "runner.result",
        request.thread_id,
        {
            "request_id": request.id,
            "skill": out.skill.ref,
            "digest": out.skill.digest,
            "status": out.status,
            "duration_ms": out.duration_ms,
        },
    )
    card = outcome_card(request, out)
    await store.save_card(card, author=f"runner:{request.runner}", change="runner.result")


@router.websocket("/ws")
async def runner_socket(ws: WebSocket, store: StoreDep, hub: HubDep, settings: SettingsDep) -> None:
    """A runner's one outbound connection. First message must be ``hello``."""
    if not _token_ok(ws, settings):
        await ws.close(code=4401)
        return
    await ws.accept()
    try:
        first = RunnerMessage.model_validate(await ws.receive_json())
        if first.type != "hello":
            raise ValueError("say hello first")
        info = RunnerInfo(**RunnerHello.model_validate(first.payload).model_dump())
    except (ValidationError, ValueError) as exc:
        await ws.send_json({"type": "error", "payload": {"message": str(exc)[:200]}})
        await ws.close(code=4400)
        return
    hub.connect(info, ws)
    audit.record(
        f"runner:{info.runner}",
        "runner.connected",
        None,
        {"owner": info.owner, "version": info.version, "skills": [s.ref for s in info.skills]},
    )
    await ws.send_json({"type": "hello", "payload": {"ok": True, "owner": info.owner}})
    try:
        while True:
            try:
                msg = RunnerMessage.model_validate(await ws.receive_json())
                if msg.type == "ack":
                    await _on_ack(store, hub, info.owner, RunAck.model_validate(msg.payload))
                elif msg.type == "result":
                    await _on_result(store, hub, info.owner, RunOutcome.model_validate(msg.payload))
            except ValidationError as exc:
                await ws.send_json({"type": "error", "payload": {"message": str(exc)[:200]}})
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(info.owner, ws)
        audit.record(f"runner:{info.runner}", "runner.disconnected", None, {"owner": info.owner})
