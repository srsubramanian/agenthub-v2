# Team Hub design docs

Start with the [project brief](team-hub-brief.md): the vision, design principles and guardrails
that every change must follow, copied from subra's Claude Doc. Then the root [`CLAUDE.md`](../CLAUDE.md): its **Design guardrails** section is the short list
of decisions that must not be undone. These docs hold the reasoning and the detail. Each doc ends
with its own open decisions.

Keep this page true: when a PR builds part of a design or changes a decision, update the doc's
status line and the table below in the same PR.

## Status (checked against the code on 2026-12-05)

| Doc | What it covers | Built | Still design |
| --- | --- | --- | --- |
| [ambient-agents.md](ambient-agents.md) | Where the agents are and the order of next steps | Briefing, Release and Ops watch agents on demo data, with Claude wording, woken by events | Real data, Quality, Knowledge, feedback loop |
| [event-layer.md](event-layer.md) | How events wake agents: `HubEvent`, routes, wake ledger, more than one worker | Local event layer on demo data: events API, routing, wake ledger, Release agent reacting live; one run at a time per thread and an outbox for run results, so several workers can share the queue | Adapters for real systems, EventBridge and SQS deployment, debounce |
| [specialist-agents.md](specialist-agents.md) | The agent contract: per-agent tool allowlists and MCP, questions between agents, the incident orchestrator, card ownership, evals | `AgentSpec` per agent, spec check, dispatcher enforcement of card kinds, areas and reviews; tool gateway with per-agent allowlists over connector tools and MCP servers (pinned, read-only; demo source-control server); typed questions between agents; Ops watch; the incident orchestrator (one incident card, rollback suggestion as a Review); the investigate step (cited findings as a labelled hint); the eval harness in CI | Real MCP servers, question contract evals, runs against a real model |
| [brain-schema.md](brain-schema.md) | How the hub remembers what people teach it | Nothing | All of it |
| [claude-locally.md](claude-locally.md) | Bedrock in production, Anthropic API for local testing | `teamhub_shared.llm`, canvas assistant, card wording | |
| [hub-runner.md](hub-runner.md) | Running allowlisted skills on a person's laptop | Local example: outbound WebSocket, versioned and digest-pinned skills, local confirm | SSO device login, signed bundles, packaging, `change` skills |
| [prod-validation.md](prod-validation.md) | The Playwright prod suite that runs outside AWS | Results endpoint, S3 artifacts by presigned URL, validation and missed-run cards, reporter | Runner skill for the suite, scheduled machine, mailbox OTP |

Decided but with no design doc yet: the single-screen canvas and drill-down levels, workstream
ownership, private-first chat edits, the parts catalog, append-only history for time travel, and
both themes. Their rules are in the root `CLAUDE.md` and the scoped `CLAUDE.md` files; the code is
the reference (`teamhub_shared.parts`, `teamhub_shared.edits`, `services/api/.../editing.py`,
`ownership.py`, `web/src/components/`).

## Decisions that are still open

Do not bake these into code; keep them behind config or an interface and ask first.

- Where test results live, the on-call and paging tool, and how each system of record delivers
  events
- The pilot teams
- When approver role holders move from the config file to a system such as ServiceNow groups
- Who approves a page (today: the card owner)
- Whether a shared chat edit needs the card owner's approval (today: applies at once, with undo)
- Change-risk scoring, Snowflake skills
- How the hub runner is packaged and which MDM ships it
- How long S3 keeps validation artifacts (30 days is a placeholder)

Decided on 2026-12-05 and recorded in the brief: self-hosted LangGraph on ECS as the agent runtime;
the hub inside the existing portal shell; approvers per review type (release manager, on-call lead
of the affected team, incident lead), with the role holders in a config file for now
(`TEAMHUB_RELEASE_MANAGER`, `TEAMHUB_ON_CALL_LEADS`, `TEAMHUB_INCIDENT_LEADS`, else
`TEAMHUB_DEFAULT_APPROVER`); the hub runner in packaged Python; Jira for tickets, Jenkins for builds
and deployments, ServiceNow for change tickets, and CloudWatch or Splunk for alerts; area leads own
the brain's facts, re-checked every 30 days. The code routes reviews by type in
`teamhub_shared.approvers`.

## Known gaps between the design and the code

The work to close these is listed in [TODO.md](TODO.md).

Found in the 2026-12-05 review. They are listed so nobody builds on an assumption that is not
true yet. Remove a line when its fix merges.

- **Identity is a stand-in.** The API trusts the `X-Teamhub-User` header, and routes marked
  "Internal:" (`POST /v1/cards`, on-call and workstream definitions, review request and
  withdraw) check no caller at all.
- **The card frame is only partly enforced.** `why`, `urgency` and `thread_id` are required;
  `sources` may be empty, `owner` may be missing, and `thread_id` is not checked for being a real
  release, incident or change ID. `Card.body` (legacy, free-form) is still accepted.
- **Append-only is a convention, not a database rule.** Nothing in the migrations stops an
  `UPDATE` or `DELETE` on history tables. Inbox items change status in place.
- **Past values are not snapshotted.** A card stores query references, so an old card version
  shows today's numbers. Time travel needs this before it can be trusted.
- **Undo of a shared edit** can be done by anyone, including on a workstream they do not own.
- **No executor.** An approved review is recorded and nothing outside the hub changes.
- **OpenSearch is not used yet**, and nothing indexes into it.
- **Live updates are per API process.** Two API instances would not see each other's changes.
