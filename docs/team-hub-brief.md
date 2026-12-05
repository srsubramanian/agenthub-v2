# Team Hub – Project Brief

> **Source:** this is a copy of the [Team Hub – Project Brief](https://claude.ai/artifact/N6BTpHgzRuGRfoVrb9L8o1) Claude Doc, exported on 2026-12-05. The Doc is the source: change it there first, then re-export it here in the same PR.
>
> Its design principles and guardrails bind every change in this repo. The root `CLAUDE.md` loads this file into every Claude Code session, and `tools/check_guardrails.py` enforces the parts that code can check.

Dec 4, 2026 · subra

## Vision

Team Hub is one living canvas where application teams and their leadership see what is happening now: deployments, testing, risks, incidents and decisions. There are no fixed pages to navigate. Ambient agents watch the team's systems, and the canvas reshapes itself around what matters at this moment.

Design principles:

- **Pull, don't ask people to type.** Data comes from systems of record (Jira, CI/CD, change tickets, test runs, alerts). People only add what no system knows: decisions, notes, blockers.
- **The screen morphs by time and events.** Monday shows the week ahead, release night shows the live window, an alert turns the canvas into an incident view.
- **Calm by default.** Most things sit quietly at the edge; only one item at a time takes the centre. Every card says why it is there.
- **An agent at everyone's service.** Each person has their own space to ask the hub agent questions and teach it.
- **A brain the team builds.** Facts people teach are reviewed, owned, cited in answers, and refreshed when they go stale.
- **Safe for a regulated environment.** Agents are read-only by default; anything that changes state goes through a named approver and an audit log.

## Who it serves

Five audiences use the same canvas through different lenses (Me, My teams, Leadership).

| Audience | What they need to know |
| --- | --- |
| Engineers | What deploys when, which version is in which environment, who owns what, how to debug |
| Leads and QA | Release readiness, test progress, blockers, what other teams need from them |
| Release manager | Every team's releases on one calendar, conflicts, gates, the live deployment window |
| On-call and support | Open incidents, recent changes, who to page, status-update drafts |
| Leadership | Trends, not detail: change failure rate, error budget, blocker age, on-time releases, top risks |

The ten areas teams watch daily: production health, payment flow (authorization rates, settlement, reconciliation, chargebacks), changes and releases, pipelines, testing, work in flight, environments, data jobs, security and compliance, people and support.

## The experience

Four surfaces make up the hub. Mockups live on the [Team Hub interface canvas](https://claude.ai/artifact/LTEpzu9MaFRa2DFnKZnJe7) (page "Living hub").

- **Team canvas.** Agents post cards with an urgency score and a "why it's here" line; the canvas sorts by score, so it reshapes itself. The most urgent card grows, the rest shrink or fade back. Example moments: window opens in 20 minutes, deployment live, morning after, week ahead, Sev 2 incident, testing crunch.
- **My space.** Each person's own screen: what needs them now, what they owe, what the hub is watching for them, and a conversation with the hub agent. Answers come with sources and actions (pin to team canvas, watch this, ask the owner).
- **The brain.** Live context from connected systems plus facts the team teaches. Each fact has a source, an owner and a status (verified, pending review, needs re-check). Questions the hub couldn't answer show as gaps for the likely owner to fill.
- **Skills.** Reusable know-how anyone can add or refine: runbooks, checklists, debug queries (for example Snowflake traces), automations and canvas widgets. Edits go through owner review and create a new version; skills follow the open Agent Skills (SKILL.md) format so they also work in Claude Code and other agents.

Interaction rules: anyone can pin a card, ask for one, or add one; a lens switch (Me, My teams, Leadership) changes what is ranked, not the data.

## Ambient agents

Five background agents keep the canvas alive. Each wakes on an event or a schedule, checks its area, and decides whether anything deserves attention.

| Agent | Watches | Wakes on | Typical output |
| --- | --- | --- | --- |
| Release | Change tickets, deploy calendar, freeze windows, go/no-go gates, change risk | Ticket updated, pipeline events, hourly on release days | Slipping-release card, go/no-go draft, live window view |
| Quality | Test runs, defects, UAT sign-offs, flaky tests, broken main | Test run finished, new critical defect, nightly regression | Below-bar release card, sign-off nudges |
| Ops watch | Alerts, SLOs, error budget, authorization and decline rates, settlement batches, on-call | Alert fires, fast SLO burn, batch past its deadline | Incident card with likely cause, status-update draft |
| Knowledge | Unanswered questions, stale facts, new skills, postmortems | Unanswered question, source changed, weekly sweep | Teach requests to owners, re-check requests |
| Briefing | Everything above | 8 AM, end of day, after each window | Morning overnight-plus-today view, on-call handoff, leadership summary |

How agents reach people (LangChain's ambient-agent pattern):

- **Card**: posted to the team canvas with an urgency score and a reason.
- **Notify**: an inbox item, no action needed.
- **Question**: the agent is stuck or missing knowledge.
- **Review**: the agent drafted something (status update, Slack post, release hold, rollback) that a named person must approve. Implemented with LangGraph interrupts; the hub inbox renders each review from the interrupt's response schema.

Memory loop: seed from history, agent proposes, person gives feedback, agent acts, outcomes follow, and a nightly "dreaming" job writes feedback and outcomes back into memory and flags stale or duplicate facts.

Noise control: one digest per person, at most one big card at a time, and a per-agent metric of how often people act on its check-ins.

## Architecture and stack

One Python codebase runs as two processes, an API service and agent workers, behind a React micro-frontend on AWS.

_Diagram in the Doc: Team Hub architecture, events to agents to Aurora to every screen._

Events and schedules start agent runs; agents write cards, inbox items and memory to Aurora; the API streams changes to the canvas and answers coding agents over MCP. Review decisions travel back through the API and resume the paused agent run.

- **Python for the backend**: the agents are LangGraph, and data work (Snowflake, test results, risk scoring) is Python-native. One repo holds shared models, connectors and the audit helper.
- **Two processes, one image to start**: the API stays fast and always on; workers run long, retry, and hold different IAM roles. Split into separately scaled ECS services as agent load grows.
- **TypeScript and React for the frontend**: built as one more micro-frontend in the existing portal shell; TypeScript types generated from the FastAPI OpenAPI schema.
- **State on Postgres**: LangGraph's Postgres checkpointer lets runs pause for hours awaiting review; the Postgres Store holds long-term memory.
- **Meaningful thread IDs**: release ID, incident ID or change ticket, so every event about one thing lands in one thread.

## Repo layout and Claude Code setup

One monorepo, organized so Claude Code loads only the instructions for the code it touches.

```text
team-hub/
├── CLAUDE.md                  # under 200 lines: what the hub is, repo map, commands, global rules
├── .mcp.json                  # Jira, GitHub, Snowflake (read-only); secrets via ${ENV}
├── .claude/
│   ├── settings.json          # allow pytest/ruff/npm test; deny .env, prod creds, generated/; hooks
│   ├── rules/                 # path-scoped: python, api-contracts, agent-safety, frontend, migrations
│   ├── skills/                # add-agent, add-card-type, release-checklist
│   ├── agents/                # reviewer, security-auditor, test-writer
│   └── hooks/                 # format.sh (after edits), guard-secrets.sh (before commands)
├── packages/shared/CLAUDE.md  # data models, connectors, audit helper
├── services/api/CLAUDE.md     # FastAPI conventions
├── services/agents/CLAUDE.md  # LangGraph conventions, triggers, evals
└── web/CLAUDE.md              # React micro-frontend conventions
```

- Per-folder `CLAUDE.md` files load only when Claude works in that folder; path-scoped rules load only for matching files.
- `settings.json` permissions and hooks are enforced; `CLAUDE.md` and rules are guidance. Non-negotiable deny rules go in managed settings.
- Settings are not inherited from parent folders, so a subfolder you start Claude from needs its own deny rules.
- Keep it efficient: review `CLAUDE.md` changes in pull requests, prune after major model releases, retire unused skills, and package conventions shared across repos as an internal plugin.

## Guardrails

Agents observe freely and act only with a named human's approval.

- **Read-only by default.** Agent workers use their own IAM roles with read access to pipelines, tickets, Snowflake and observability; the public API never holds those permissions.
- **Review before any state change.** Sending, posting, paging, holding a release and rolling back are always review items with a named approver. Card posting and reads run without review.
- **Identity and audit.** Each agent has its own identity and scoped permissions. Everything it reads, concludes and proposes is written to an audit log in Aurora.
- **Sources on every answer.** Answers cite the systems and team-taught facts they used, including who taught each fact.
- **No sensitive data on cards.** Cards and the brain hold operational facts, never cardholder data or credentials.
- **Data stays in your accounts.** Agents and memory run on your AWS stack; any hosted agent runtime must be self-hosted or hybrid.

## Local actions and the hub runner

Some card actions only make sense on a person's laptop: a Snowflake trace with their own login, Claude Code opened in the right repo, or a diagnostic script against a local checkout.

- **First iteration: deep links.** Cards open VS Code, JetBrains or Claude Code in the right repo. They only go one way, so the hub never learns what happened.
- **Later iteration: the hub runner.** A small signed program on each laptop runs allowlisted skills for the hub and sends the result back to the card and the audit log. Decided on 5 December 2026; a local example already runs in the agenthub-v2 repo.

How the runner stays safe:

- **Outbound only.** It signs in with company SSO and opens one WebSocket to the hub. It never listens on a port.
- **Named, versioned skills only.** Never free-form commands. Every request pins the skill by name, version and digest, and a published version never changes; a fix is a new version.
- **The person confirms each run.** A dialog on the laptop shows the skill, its inputs and who asked. A person can let a read-only skill run without asking.
- **Two keys for changes.** A skill that changes state needs an approved review with a named approver, then the person's own confirmation.
- **Nothing sensitive comes back.** Outputs are redacted with the same rules as cards, and every request, confirmation and result is audited.
- **Kill switch.** An admin can switch off one skill version or every runner.

Results land in the person's own space first and reach the team canvas only when pinned. The pilot runs read-only skills only. Build order: the message contract, a runner with one read-only skill, hardening (signing, sandbox limits, redaction, kill switch, MDM packaging, security review), then change skills behind reviews.

## Rollout plan

Start with the Briefing and Release agents, read-only, for 2 or 3 teams, and widen only after each gate is met.

_Diagram in the Doc: rollout in 3 phases with 2 gates._

Phases are sequential, not to scale; dates are set once the pilot teams are chosen. The gates are measured with each agent's act-on rate and the audit log.

## Open decisions

- [ ] Systems of record (partly decided).

  Decided on 5 December 2026: tickets live in Jira, builds and deployments in Jenkins, change tickets in ServiceNow, and alerts come from CloudWatch or Splunk. Still open: where test results live, and the on-call and paging tool.
- [ ] Pick the 2 or 3 pilot teams.
- [x] Agent runtime.

  Decided on 5 December 2026: self-hosted LangGraph on ECS. EventBridge sends events to an SQS queue, and a long-lived worker reads it (PR 11). LangSmith Agent Server was set aside because its tested production path is Kubernetes with an Enterprise license, outside the ECS stack.
- [x] Where the hub lives.

  Decided on 5 December 2026: a new micro-frontend in the existing portal shell. The portal handles sign-in and the theme.
- [x] Who approves which review types.

  Decided on 5 December 2026: release holds go to the release manager, rollbacks to the on-call lead of the affected team, and status-page updates to the incident lead.

  Decided on 5 December 2026, for now: the people who hold each role come from a config file. Moving that to a system such as ServiceNow groups is left for later.
- [x] Who owns the brain.

  Decided on 5 December 2026: each area's lead owns and verifies that area's facts, and stale facts are re-checked every 30 days.
- [ ] Change-risk scoring: build in-house from change history, or use a vendor model.
- [ ] How the Snowflake debug explorer joins the hub as skills.
- [x] Hub runner language.

  Decided on 5 December 2026: packaged Python. The working runner in agenthub-v2 is already Python and shares the hub's message models, so the team keeps one language.

## References

Ideas the design borrows, and the docs behind the build.

| Topic | Why it matters here | Source |
| --- | --- | --- |
| Ambient agents and the agent inbox | Event-driven agents; notify, question, review | [LangChain: Introducing ambient agents](https://blog.langchain.com/introducing-ambient-agents) |
| Proactive agents in production | Triggers, memory lifecycle, dreaming, act-on-rate metric | [LangChain: What we've learned building proactive agents](https://langchain.com/blog/what-weve-learned-building-proactive-agents) |
| Reference implementation | Ambient email agent with inbox review and memory | [agents-from-scratch](https://github.com/langchain-ai/agents-from-scratch) |
| Interrupts and review | Pause, approve, edit, reject, resume | [LangGraph human-in-the-loop](https://docs.langchain.com/oss/python/concepts/human-in-the-loop) |
| Schedules and patterns | Watch mode, digest, goals, dreaming, swarm | [Managed Deep Agents patterns](https://docs.langchain.com/langsmith/python/managed-deep-agents-patterns) |
| Long-term memory on Postgres | Brain storage in Aurora | [LangChain long-term memory](https://docs.langchain.com/oss/python/langchain/long-term-memory) |
| Generative UI | Agent composes the canvas from your own components | [A2UI 1.0](https://developers.googleblog.com/en/a2ui-10-build-delightful-fast-reliable-agentic-experiences/) |
| UI inside agent chats | Hub cards rendered in Claude and other clients | [MCP Apps](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/) |
| Portable skills | Skills usable by the hub and coding agents | [Agent Skills](https://agentskills.io/) |
| Claude Code project setup | Folder structure, scoped rules, monorepos | [.claude directory](https://code.claude.com/docs/en/claude-directory), [large codebases](https://code.claude.com/docs/en/large-codebases) |
| Verified knowledge | Expert-owned facts, stale flags | [Guru: AI source of truth](https://www.getguru.com/pt/blog/ai-source-of-truth-for-agents) |
| Change risk scoring | Risk score per release on go/no-go | [Meta Diff Risk Score](https://engineering.fb.com/2025/08/06/developer-tools/diff-risk-score-drs-ai-risk-aware-software-development-meta/) |
| Calm technology | Periphery-first design for the morphing canvas | [Calm technology](https://en.wikipedia.org/wiki/Calm_technology) |
