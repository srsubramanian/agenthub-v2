"""Prod validation results: what a Playwright run posts to the hub, and the card it becomes.

The prod regression suite runs outside AWS (login needs an emailed OTP, see
``docs/prod-validation.md``). A reporter in the suite posts a :class:`ValidationResult` to the API;
the API stores it as an append-only :class:`ValidationRun` and posts a card built here. A schedule
check posts a "didn't run" card for any expected run that never reported.

Everything here is pure: no I/O, so the API, the worker and tests share it.
"""

import hashlib
from datetime import UTC, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

from teamhub_shared.models import (
    AgentName,
    Area,
    Card,
    CardKind,
    NotRunReason,
    Source,
    ValidationResult,
    ValidationRun,
    ValidationSchedule,
    ValidationStatus,
    ValidationTrigger,
)
from teamhub_shared.parts import (
    MAX_ITEMS,
    ActionBarPart,
    CalloutPart,
    CardAction,
    StatPart,
    Status,
    StatusItem,
    StatusListPart,
    TextPart,
    Tone,
)

AGENT = AgentName.quality  # the Quality agent owns test results on the canvas
SLOT_EARLY = timedelta(minutes=30)  # a run may start this long before its slot and still count
ARTIFACT_PATH = "/v1/validation/artifacts"  # redirects to a fresh short-lived S3 link
MAX_SOURCES = 6


# --- Threads and cards ----------------------------------------------------------------------------


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y%m%dT%H%MZ")


def match_slot(result: ValidationResult, schedules: list[ValidationSchedule]) -> datetime | None:
    """The schedule slot a scheduled run answers: the latest slot it started near."""
    if result.scheduled_for is not None:
        return result.scheduled_for.astimezone(UTC)
    if result.trigger != ValidationTrigger.schedule:
        return None
    best = None
    for s in schedules:
        if s.team != result.team or s.suite != result.suite:
            continue
        grace = timedelta(minutes=s.grace_minutes)
        for slot in s.slots(result.started_at + SLOT_EARLY, lookback=grace + SLOT_EARLY):
            if slot - SLOT_EARLY <= result.started_at <= slot + grace:
                best = slot if best is None or slot > best else best
    return best


def validation_thread(result: ValidationResult, slot: datetime | None) -> str:
    """Release runs join the release's thread; scheduled runs get one thread per slot."""
    if result.release_id:
        return result.release_id
    if slot is not None:
        return slot_thread(result.suite, slot)
    return f"{result.suite}:manual-{_stamp(result.started_at)}"


def slot_thread(suite: str, slot: datetime) -> str:
    return f"{suite}:{_stamp(slot)}"


def card_id_for(team: str, thread_id: str, suite: str) -> str:
    """One card per suite and thread, so a late result replaces a "didn't run" card."""
    digest = hashlib.sha256(f"{team}|{suite}|{thread_id}".encode()).hexdigest()[:12]
    return f"card_pv_{digest}"


def artifact_link(key: str) -> str:
    """Hub link for an S3 artifact. Cards keep this, never a presigned URL, which would expire."""
    return f"{ARTIFACT_PATH}?key={quote(key, safe='/')}"


def _artifact_kind(key: str) -> str:
    if key.endswith((".png", ".jpg", ".jpeg")):
        return "screenshot"
    if key.endswith(".zip") and "trace" in key.rsplit("/", 1)[-1]:
        return "trace"
    if key.endswith(".webm"):
        return "video"
    return "file"


def run_sources(run: ValidationRun) -> list[Source]:
    r = run.result
    sources = []
    if r.report_key:
        sources.append(Source(system="report", ref=artifact_link(r.report_key)))
    if r.report_url:
        sources.append(Source(system="report", ref=r.report_url))
    for f in r.failures:
        for key in f.artifacts:
            sources.append(Source(system=_artifact_kind(key), ref=artifact_link(key)))
    sources = sources[:MAX_SOURCES]
    return sources or [Source(system="playwright", ref=f"validation-run:{run.id}")]


def _duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def _subject(result: ValidationResult) -> str:
    return f"Prod validation for {result.release_id}" if result.release_id else "Prod validation"


def validation_card(
    run: ValidationRun, schedule: ValidationSchedule | None = None, slot: datetime | None = None
) -> Card:
    r = run.result
    subject = _subject(r)
    release = r.trigger == ValidationTrigger.release
    when = slot or r.started_at
    parts: list = []
    actions = [CardAction.open_detail, CardAction.pin, CardAction.watch]
    sources = run_sources(run)
    if sources[0].system != "playwright":
        actions = [CardAction.open_detail, CardAction.open_source, CardAction.pin, CardAction.watch]

    if run.status == ValidationStatus.not_run:
        title = f"{subject} didn't run"
        if r.not_run_reason == NotRunReason.login_failed:
            why = "Login failed: the saved session most likely expired and needs a new OTP"
            text = (
                f"Refresh the saved login on {r.machine} by running the login step once and "
                "typing the OTP from the test mailbox, then start the run again."
            )
        else:
            why = f"The run on {r.machine} stopped before any test ran"
            text = f"Check {r.machine}: the suite could not start ({r.not_run_reason})."
        urgency = 70 if release else 60
        parts += [CalloutPart(tone=Tone.warn, text=text)]
    else:
        ran = r.passed + r.failed + r.flaky
        if run.status == ValidationStatus.failed:
            title = f"{subject} failed: {r.failed} of {ran} tests"
            why = f"{r.failed} prod check(s) failed" + (" after the release" if release else "")
            urgency = 85 if release else 75
            tone = Tone.bad
        elif run.status == ValidationStatus.flaky:
            title = f"{subject} passed with {r.flaky} flaky test(s)"
            why = f"{r.flaky} test(s) passed only on retry"
            urgency = 40
            tone = Tone.warn
        else:
            title = f"{subject} passed: {r.passed} of {ran} tests"
            why = "Latest scheduled prod check" if not release else "Prod checks after the release"
            urgency = 20
            tone = Tone.good
        parts.append(StatPart(label="Passed", value=f"{r.passed + r.flaky} of {ran}", tone=tone))
        if r.failures:
            items = [
                StatusItem(label=f.title[:80], status=Status.fail, detail=f.error)
                for f in r.failures[:MAX_ITEMS]
            ]
            parts.append(StatusListPart(title="Failed tests", items=items))
            if len(r.failures) > MAX_ITEMS or r.failed > len(r.failures):
                parts.append(TextPart(text=f"{r.failed} failed in total; the report has them all."))
        if run.status == ValidationStatus.failed:
            linked = sources[0].system != "playwright"
            text = (
                "Open the sources below for screenshots and traces of each failure."
                if linked
                else "No screenshots or traces were uploaded for this run."
            )
            parts.append(CalloutPart(tone=Tone.bad, text=text))
    seconds = (r.finished_at - r.started_at).total_seconds()
    parts.append(
        TextPart(
            text=f"{r.suite}@{r.suite_version} on {r.machine}, {_duration(seconds)}, "
            f"{r.trigger.value} run"
        )
    )
    parts.append(ActionBarPart(actions=actions[:4]))
    ttl = timedelta(days=3) if release else timedelta(hours=24)
    return Card(
        id=run.card_id,
        team=r.team,
        agent=AGENT,
        thread_id=run.thread_id,
        kind=CardKind.validation,
        area=Area.testing,
        title=title[:120],
        why=why[:200],
        urgency=urgency,
        owner=schedule.owner if schedule else None,
        expires_at=max(when, r.finished_at) + ttl,
        parts=parts,
        actions=actions,
        sources=sources,
    )


def missed_card(schedule: ValidationSchedule, slot: datetime) -> Card:
    """The card for a scheduled run that never reported."""
    thread = slot_thread(schedule.suite, slot)
    local = slot.astimezone(ZoneInfo(schedule.timezone)).strftime("%H:%M")
    where = f" on {schedule.machine}" if schedule.machine else ""
    return Card(
        id=card_id_for(schedule.team, thread, schedule.suite),
        team=schedule.team,
        agent=AGENT,
        thread_id=thread,
        kind=CardKind.validation,
        area=Area.testing,
        title="Prod validation didn't run",
        why=f"No result arrived for the {local} run{where}",
        urgency=55,
        owner=schedule.owner,
        expires_at=slot + timedelta(hours=24),
        parts=[
            CalloutPart(
                tone=Tone.warn,
                text=f"Check that {schedule.machine or 'the machine'} is awake and online, and "
                "that the saved login has not expired. A late result replaces this card.",
            ),
            TextPart(text=f"{schedule.suite}, expected at {local} {schedule.timezone}"),
            ActionBarPart(actions=[CardAction.open_detail, CardAction.ask_owner, CardAction.pin]),
        ],
        actions=[CardAction.open_detail, CardAction.ask_owner, CardAction.pin],
        sources=[Source(system="hub", ref=f"validation-schedule:{schedule.suite}")],
    )


def due_slots(schedule: ValidationSchedule, now: datetime) -> list[datetime]:
    """Slots whose grace period has ended in the last 24 hours."""
    grace = timedelta(minutes=schedule.grace_minutes)
    return [s for s in schedule.slots(now) if s + grace <= now]
