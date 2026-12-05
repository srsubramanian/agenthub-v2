"""Made-up events for local runs and tests, and a small CLI that fires them at the API.

    uv run python -m teamhub_shared.sample_events build-failed
    uv run python -m teamhub_shared.sample_events build-passed --change CHG-1042
    uv run python -m teamhub_shared.sample_events story      # a short release day, step by step

Every name and number here is fake (demo team ``payments-core``, change ``CHG-1042``). Each call
makes a fresh ``raw_id`` unless ``--raw-id`` is given, so firing the same ``--raw-id`` twice shows
idempotency: the second one is accepted as a duplicate and wakes nobody.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from teamhub_shared.events import EventType, HubEvent

TEAM = "payments-core"
CHANGE = "CHG-1042"
BRANCH = "main"


def _raw(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


def _run_id() -> str:
    return f"run-{900 + int(time.time()) % 100}"


def build(
    passed: bool,
    *,
    team: str = TEAM,
    change: str | None = CHANGE,
    branch: str = BRANCH,
    run_id: str | None = None,
    raw_id: str | None = None,
    at: datetime | None = None,
) -> HubEvent:
    run_id = run_id or _run_id()
    data = {"pipeline": "settlement-service", "run_id": run_id, "branch": branch}
    if not passed:
        data["failed_step"] = "integration tests"
    if change:
        data["change_id"] = change
    return HubEvent(
        type=EventType.build_passed if passed else EventType.build_failed,
        source="ci",
        raw_id=raw_id or _raw(run_id),
        team=team,
        ref=change or run_id,
        occurred_at=at or datetime.now(UTC),
        data=data,
    )


def tests(
    failed: int, *, team: str = TEAM, change: str = CHANGE, raw_id: str | None = None
) -> HubEvent:
    run_id = f"reg-{uuid4().hex[:4]}"
    return HubEvent(
        type=EventType.test_run_finished,
        source="tests",
        raw_id=raw_id or _raw(run_id),
        team=team,
        ref=change,
        occurred_at=datetime.now(UTC),
        data={
            "suite": "regression",
            "run_id": run_id,
            "passed": 212 - failed,
            "failed": failed,
            "branch": BRANCH,
            "change_id": change,
        },
    )


def deploy(
    status: str = "succeeded", *, team: str = TEAM, change: str = CHANGE, raw_id: str | None = None
) -> HubEvent:
    return HubEvent(
        type=EventType.deploy_finished,
        source="ci",
        raw_id=raw_id or _raw("deploy"),
        team=team,
        ref=change,
        occurred_at=datetime.now(UTC),
        data={
            "service": "settlement-service",
            "version": "4.2.0",
            "environment": "production",
            "status": status,
            "change_id": change,
        },
    )


def ticket(
    to_status: str, *, team: str = TEAM, change: str = CHANGE, raw_id: str | None = None
) -> HubEvent:
    return HubEvent(
        type=EventType.ticket_moved,
        source="change",
        raw_id=raw_id or _raw(change),
        team=team,
        ref=change,
        occurred_at=datetime.now(UTC),
        data={"key": change, "to_status": to_status, "change_id": change},
    )


DEMO_ALERT = "ALR-2041"


def alert(
    *,
    team: str = TEAM,
    raw_id: str | None = None,
    alert_id: str | None = None,
    severity: str = "sev2",
    resolved: bool = False,
) -> HubEvent:
    alert_id = alert_id or f"ALR-{uuid4().hex[:5]}"
    return HubEvent(
        type=EventType.alert_resolved if resolved else EventType.alert_fired,
        source="alerts",
        raw_id=raw_id or (f"{alert_id}:resolved" if resolved else alert_id),
        team=team,
        ref=alert_id,
        occurred_at=datetime.now(UTC),
        data={
            "alert_id": alert_id,
            "severity": severity,
            "title": "Settlement p99 latency over 2s",
            "service": "settlement-service",
        },
    )


def samples(
    change: str, team: str, raw_id: str | None, alert_id: str | None = None
) -> dict[str, Callable[[], HubEvent]]:
    return {
        "build-failed": lambda: build(False, team=team, change=change, raw_id=raw_id),
        "build-passed": lambda: build(True, team=team, change=change, raw_id=raw_id),
        "tests-failed": lambda: tests(3, team=team, change=change, raw_id=raw_id),
        "tests-passed": lambda: tests(0, team=team, change=change, raw_id=raw_id),
        "deployed": lambda: deploy(team=team, change=change, raw_id=raw_id),
        "ticket-approved": lambda: ticket("approved", team=team, change=change, raw_id=raw_id),
        "ticket-on-hold": lambda: ticket("on_hold", team=team, change=change, raw_id=raw_id),
        "alert": lambda: alert(team=team, raw_id=raw_id, alert_id=alert_id),
        "alert-resolved": lambda: alert(
            team=team, raw_id=raw_id, alert_id=alert_id or DEMO_ALERT, resolved=True
        ),
    }


# A short release day: green, then a red build drafts a hold, then a fix withdraws it.
STORY = [
    ("build-passed", "main goes green: the release card says on track"),
    ("build-failed", "a build fails: the card turns red and a hold is drafted for priya.n"),
    ("tests-failed", "regression tests fail too: one more red gate on the same card"),
    ("build-passed", "the fix lands: build gate back to green"),
    ("tests-passed", "tests pass: the card is on track and the hold is withdrawn"),
    ("deployed", "deployed to production: the card says released"),
]


# An incident: a deploy, then an alert on the same service, then it resolves.
INCIDENT_STORY = [
    ("deployed", "settlement-service 4.2.0 reaches production: the release card says released"),
    (
        "alert",
        "a sev2 alert on the same service: Ops watch posts an alert card, sees the deploy "
        "and hands over; the incident card appears and a rollback suggestion goes to priya.n",
    ),
    ("alert-resolved", "the alert resolves: the incident closes and the suggestion is withdrawn"),
]


def post(api: str, event: HubEvent, token: str | None = None) -> dict:
    if not api.startswith(("http://", "https://")):
        raise ValueError("--api must be an http(s) URL")
    body = json.dumps(event.model_dump(mode="json")).encode()
    req = urllib.request.Request(f"{api}/v1/events", data=body, method="POST")  # noqa: S310
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - local dev tool
        return json.loads(resp.read())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sample_events", description=__doc__.split("\n")[0])
    p.add_argument("event", choices=[*samples(CHANGE, TEAM, None), "story", "incident-story"])
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--change", default=CHANGE)
    p.add_argument("--team", default=TEAM)
    p.add_argument("--raw-id", help="Fixed source ID, to try a replay")
    p.add_argument("--alert", help="Alert ID for alert and alert-resolved (default: a new one)")
    p.add_argument("--pause", type=float, default=4.0, help="Seconds between story steps")
    p.add_argument("--print", action="store_true", help="Print the event instead of sending it")
    args = p.parse_args(argv)

    stories = {"story": STORY, "incident-story": INCIDENT_STORY}
    steps = stories.get(args.event, [(args.event, "")])
    if args.event == "incident-story":
        args.alert = args.alert or f"ALR-{uuid4().hex[:5]}"  # one alert for the whole story
    for i, (name, note) in enumerate(steps):
        event = samples(args.change, args.team, args.raw_id, args.alert)[name]()
        if args.print:
            print(json.dumps(event.model_dump(mode="json"), indent=2))
            continue
        try:
            out = post(args.api, event)
        except urllib.error.URLError as exc:
            print(f"could not reach the API at {args.api}: {exc}", file=sys.stderr)
            return 1
        seen = " (duplicate: nothing woken)" if out.get("duplicate") else ""
        print(f"{event.type} {event.ref} {out['key']}{seen}" + (f"  # {note}" if note else ""))
        if i < len(steps) - 1:
            time.sleep(args.pause)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
