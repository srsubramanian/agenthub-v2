"""Made-up cards for one team so the canvas has something real-looking to show locally.

Every name, ticket and number here is fake. The pilot team and its systems of record are still open
decisions; replace this with agent output once the Release and Briefing agents read real systems.
"""

from datetime import UTC, datetime, timedelta

from teamhub_shared.models import AgentName, Area, Card, CardKind, Source, Workstream

DEMO_TEAM = "payments-core"
DEMO_TEAM_NAME = "Payments Core"


def demo_workstreams(team: str = DEMO_TEAM) -> list[Workstream]:
    """Who owns what on the demo team. Audit evidence is left unowned so it can be claimed."""
    rows = [
        ("releases", Area.changes, "Releases", "priya.n", "marco.d"),
        ("test-automation", Area.testing, "Test automation", "marco.d", "sam.k"),
        ("vuln-break-fixes", Area.security, "Vulnerability break-fixes", "ana.r", "sam.k"),
        ("audit-evidence", Area.security, "Audit evidence", None, None),
    ]
    return [
        Workstream(id=i, team=team, area=a, label=label, owner=owner, backup=backup)
        for i, a, label, owner, backup in rows
    ]


def demo_cards(team: str = DEMO_TEAM, now: datetime | None = None) -> list[Card]:
    now = now or datetime.now(UTC)

    def at(minutes: int) -> str:
        return (now + timedelta(minutes=minutes)).isoformat()

    raw: list[dict] = [
        {
            "agent": AgentName.briefing,
            "thread_id": f"BRIEF-{now:%Y%m%d}",
            "kind": CardKind.briefing,
            "title": "Settlement 4.2 goes out tonight; main is red since 06:10",
            "why": "Daily 08:00 briefing",
            "urgency": 40,
            "parts": [
                {
                    "type": "text",
                    "text": "Overnight: 1 failed pipeline run, no Sev 1 or 2. "
                    "Today: 1 release window (CHG-1042), 2 UAT sign-offs due.",
                }
            ],
            "sources": [
                Source(system="change", ref="CHG-1042"),
                Source(system="ci", ref="run-881"),
            ],
        },
        {
            "agent": AgentName.release,
            "thread_id": "CHG-1042",
            "kind": CardKind.release_slipping,
            "area": Area.changes,
            "title": "Settlement 4.2 at risk for tonight's window",
            "why": "Window opens in 6 hours and main has been red for 2 hours",
            "urgency": 88,
            "owner": "priya.n",
            "audience": ["priya.n", "sam.k"],
            "expires_at": at(8 * 60),
            "parts": [
                {"type": "countdown", "label": "Window opens", "at": at(6 * 60)},
                {
                    "type": "status_list",
                    "title": "Go/no-go gates",
                    "items": [
                        {"label": "Change approved", "status": "ok", "detail": "CAB, yesterday"},
                        {"label": "Main green", "status": "fail", "detail": "run-881 failed"},
                        {"label": "UAT sign-off", "status": "pending", "detail": "Due 14:00"},
                        {"label": "Rollback plan", "status": "ok"},
                    ],
                },
                {
                    "type": "person",
                    "name": "Priya N.",
                    "role": "Release owner",
                    "handle": "priya.n",
                },
                {
                    "type": "callout",
                    "tone": "warn",
                    "text": "If main is not green by 16:00 the Release agent will draft a hold "
                    "for the release manager to approve.",
                },
                {"type": "action_bar", "actions": ["open_detail", "ask_owner", "watch"]},
            ],
            "sources": [
                Source(system="change", ref="CHG-1042"),
                Source(system="ci", ref="run-881"),
            ],
        },
        {
            "agent": AgentName.release,
            "thread_id": "CHG-1051",
            "kind": CardKind.go_no_go,
            "area": Area.changes,
            "title": "Refunds API 2.8 on Thursday",
            "why": "Next scheduled release for the team",
            "urgency": 22,
            "owner": "marco.d",
            "parts": [
                {"type": "countdown", "label": "Window opens", "at": at(3 * 24 * 60)},
                {"type": "progress", "label": "Checklist", "done": 3, "total": 7},
            ],
            "sources": [Source(system="change", ref="CHG-1051")],
        },
        {
            "agent": AgentName.quality,
            "thread_id": "run-881",
            "kind": CardKind.info,
            "area": Area.pipelines,
            "title": "Main is red: settlement-service build",
            "why": "Blocks tonight's release; failing for 2 hours",
            "urgency": 72,
            "owner": "sam.k",
            "audience": ["sam.k"],
            "parts": [
                {
                    "type": "stat",
                    "label": "Main pass rate (7d)",
                    "value": 91.0,
                    "unit": "%",
                    "delta": -4.0,
                    "tone": "bad",
                },
                {
                    "type": "sparkline",
                    "label": "Pass rate, last 24 runs",
                    "unit": "%",
                    "data_ref": {"query": "ci.pass_rate", "params": {"team": team}},
                },
                {
                    "type": "table",
                    "columns": ["Stage", "Result", "Since"],
                    "rows": [
                        ["unit", "passed", "06:02"],
                        ["contract-tests", "failed", "06:10"],
                        ["package", "skipped", "06:10"],
                    ],
                },
            ],
            "sources": [Source(system="ci", ref="run-881")],
        },
        {
            "agent": AgentName.ops_watch,
            "thread_id": "SLO-auth-latency",
            "kind": CardKind.info,
            "area": Area.production_health,
            "title": "Auth latency SLO burning slowly",
            "why": "Error budget dropped 9 points this week",
            "urgency": 45,
            "owner": "priya.n",
            "parts": [
                {
                    "type": "stat",
                    "label": "Error budget left",
                    "unit": "%",
                    "tone": "warn",
                    "data_ref": {"query": "slo.error_budget_left", "params": {"team": team}},
                },
                {
                    "type": "progress",
                    "label": "Budget used",
                    "done": 62,
                    "total": 100,
                    "tone": "warn",
                },
            ],
            "sources": [Source(system="alerts", ref="SLO-auth-latency")],
        },
        {
            "agent": AgentName.ops_watch,
            "thread_id": "MET-auth-rate",
            "kind": CardKind.info,
            "area": Area.payment_flow,
            "title": "Authorization rate steady",
            "why": "Within normal range for the last 24 hours",
            "urgency": 12,
            "parts": [
                {
                    "type": "sparkline",
                    "label": "Auth rate, 24h",
                    "unit": "%",
                    "threshold": 96.5,
                    "data_ref": {"query": "payments.auth_rate", "params": {"team": team}},
                },
            ],
            "sources": [Source(system="metrics", ref="payments.auth_rate")],
        },
        {
            "agent": AgentName.ops_watch,
            "thread_id": "BATCH-settle-0300",
            "kind": CardKind.info,
            "area": Area.payment_flow,
            "title": "Settlement batch finished late",
            "why": "03:00 batch ran 22 minutes past its deadline",
            "urgency": 38,
            "owner": "marco.d",
            "parts": [
                {
                    "type": "timeline",
                    "events": [
                        {"at": at(-330), "label": "Batch started", "tone": "neutral"},
                        {"at": at(-290), "label": "Deadline passed", "tone": "warn"},
                        {"at": at(-268), "label": "Batch finished, reconciled", "tone": "good"},
                    ],
                }
            ],
            "sources": [Source(system="scheduler", ref="BATCH-settle-0300")],
        },
        {
            "agent": AgentName.quality,
            "thread_id": "REL-4.2-UAT",
            "kind": CardKind.info,
            "area": Area.testing,
            "title": "UAT for Settlement 4.2: 2 sign-offs missing",
            "why": "Sign-offs due 14:00 for tonight's window",
            "urgency": 58,
            "owner": "sam.k",
            "audience": ["sam.k", "ana.r"],
            "parts": [
                {"type": "progress", "label": "Test cases passed", "done": 188, "total": 200},
                {
                    "type": "status_list",
                    "items": [
                        {"label": "Finance ops", "status": "ok"},
                        {"label": "Disputes", "status": "pending", "detail": "Ana R."},
                        {"label": "Reconciliation", "status": "pending", "detail": "Lee W."},
                    ],
                },
            ],
            "sources": [Source(system="tests", ref="REL-4.2-UAT")],
        },
        {
            "agent": AgentName.release,
            "thread_id": "ENV-versions",
            "kind": CardKind.info,
            "area": Area.environments,
            "title": "Staging is one version ahead of prod",
            "why": "Settlement 4.2 is in staging, not yet in prod",
            "urgency": 18,
            "parts": [
                {
                    "type": "diff",
                    "rows": [
                        {"field": "settlement-service", "before": "4.1.3", "after": "4.2.0"},
                        {"field": "refunds-api", "before": "2.7.1", "after": "2.7.1"},
                    ],
                    "fallback": "Prod settlement 4.1.3, staging 4.2.0",
                }
            ],
            "sources": [Source(system="deploy", ref="ENV-versions")],
        },
        {
            "agent": AgentName.briefing,
            "thread_id": "JIRA-PAY-sprint-31",
            "kind": CardKind.info,
            "area": Area.work_in_flight,
            "title": "Sprint 31: 3 blockers older than 2 days",
            "why": "Blocker age passed the team's 2-day limit",
            "urgency": 34,
            "parts": [
                {
                    "type": "table",
                    "columns": ["Ticket", "Blocked on", "Age"],
                    "rows": [
                        ["PAY-1203", "Fraud team API", "4d"],
                        ["PAY-1188", "Test data refresh", "3d"],
                        ["PAY-1210", "Design review", "2d"],
                    ],
                }
            ],
            "sources": [Source(system="jira", ref="PAY sprint 31")],
        },
        {
            "agent": AgentName.ops_watch,
            "thread_id": "JOB-recon-daily",
            "kind": CardKind.info,
            "area": Area.data_jobs,
            "title": "Reconciliation job healthy",
            "why": "All 4 data jobs finished on time",
            "urgency": 8,
            "parts": [{"type": "stat", "label": "Jobs on time", "value": "4 / 4", "tone": "good"}],
            "sources": [Source(system="scheduler", ref="JOB-recon-daily")],
        },
        {
            "agent": AgentName.knowledge,
            "thread_id": "SEC-dep-scan",
            "kind": CardKind.info,
            "area": Area.security,
            "title": "1 high finding in dependency scan",
            "why": "New high-severity finding, fix due in 14 days",
            "urgency": 30,
            "owner": "ana.r",
            "workstream": "vuln-break-fixes",
            "parts": [
                {
                    "type": "callout",
                    "tone": "warn",
                    "text": "XML parser library in refunds-api needs an upgrade.",
                },
                {"type": "countdown", "label": "Fix due", "at": at(14 * 24 * 60)},
            ],
            "sources": [Source(system="scanner", ref="SEC-dep-scan")],
        },
        {
            "agent": AgentName.knowledge,
            "thread_id": "VUL-305",
            "kind": CardKind.info,
            "area": Area.security,
            "workstream": "vuln-break-fixes",
            "title": "Base image fix for settlement-service due in 3 days",
            "why": "High finding; its fix is in run-881, which is red",
            "urgency": 52,
            "owner": "ana.r",
            "parts": [
                {"type": "countdown", "label": "Fix due", "at": at(3 * 24 * 60)},
                {
                    "type": "status_list",
                    "title": "Break-fix steps",
                    "items": [
                        {"label": "Triaged", "status": "ok", "detail": "High"},
                        {"label": "Fix merged", "status": "ok", "detail": "PR 476"},
                        {"label": "Build green", "status": "fail", "detail": "run-881"},
                        {"label": "In prod", "status": "pending"},
                    ],
                },
            ],
            "sources": [
                Source(system="scanner", ref="VUL-305"),
                Source(system="ci", ref="run-881"),
            ],
        },
        {
            "agent": AgentName.knowledge,
            "thread_id": "AUD-44",
            "kind": CardKind.info,
            "area": Area.security,
            "workstream": "audit-evidence",
            "title": "Q4 access review evidence due in 10 days",
            "why": "Quarterly evidence for the access review; no one owns it yet",
            "urgency": 26,
            "parts": [{"type": "progress", "label": "Accounts reviewed", "done": 14, "total": 20}],
            "sources": [Source(system="grc", ref="AUD-44")],
        },
        {
            "agent": AgentName.briefing,
            "thread_id": "ONCALL-handoff",
            "kind": CardKind.info,
            "area": Area.people,
            "title": "On-call handoff at 18:00",
            "why": "Priya hands over to Lee tonight",
            "urgency": 15,
            "parts": [
                {"type": "person", "name": "Lee W.", "role": "Next primary", "handle": "lee.w"},
            ],
            "sources": [Source(system="oncall", ref="ONCALL-handoff")],
        },
    ]
    return [Card.model_validate({"team": team} | c) for c in raw]
