# Ambient agents: where they are and where they go next

Status: design, no code yet (2026-12-05). Scope: one team. Builds on
[brain-schema.md](brain-schema.md), [prod-validation.md](prod-validation.md),
[hub-runner.md](hub-runner.md) and the tile feedback loop design (`tile-feedback-loop.md`, not yet
in the repo).

## Why

The brief promises a canvas that reshapes itself around what matters now, because agents watch the
team's systems and post cards as things happen. Today the agents only run when someone starts them,
and they read demo data. This doc records where the agents are, the seven next steps in order of
payoff, and the decisions we need from people before building each one.

## Rules every step keeps

These come from the root `CLAUDE.md` and `.claude/rules/agent-safety.md` and do not change in any
step below.

- **Read-only by default.** Agents read systems and post cards. Anything that sends, posts, pages,
  holds a release, rolls back or runs something on a machine is a **Review** (LangGraph
  `interrupt()`) with a named approver. The agent drafts; a separate executor with its own
  permissions acts after approval.
- **Audit everything** an agent reads, concludes or proposes, via `teamhub_shared.audit.record`.
- **Rules decide, Claude words.** Urgency, gates, sources and whether a review is needed come from
  code we can test. Claude writes the title, the `why` line and the summary, and falls back to the
  rules' words on any failure (PR 9).
- **Meaningful thread IDs**: change ticket, release, incident or `briefing:<team>:<date>`.
- **No sensitive data** on cards or in the brain: no PAN, CVV or credentials.
- **One team.** Every agent runs for the pilot team only. Cross-team and leadership views come later.
- **Connectors stay behind interfaces** (`teamhub_shared.connectors.base`), so the systems of record
  can be chosen without touching agent graphs.

## Where we are today

Four agents exist, all in `services/agents`, all LangGraph graphs run by `teamhub_agents.worker`.

| Agent | What it does | Data | How it starts |
| --- | --- | --- | --- |
| **Release** (`graphs/release.py`) | For one change (e.g. CHG-1042) it reads the change ticket and recent pipeline runs, checks the go/no-go gates (change approved, main green), scores urgency by fixed rules and posts a release card. If a gate is red before the window, it drafts `hold_release` and pauses on `interrupt()` until the named approver decides in the Inbox. | `connectors.fake.demo_systems` | `worker --agent release --ref CHG-1042`, by hand |
| **Briefing** (`graphs/briefing.py`) | Posts the team briefing card at the top of the canvas: changes in the next 24 hours, failed runs, open alerts, with urgency from a simple formula. | Same fake systems | `worker --agent briefing`, by hand |
| **Ops watch** (`graphs/ops_watch.py`) | For one alert it posts an incident card in Production health: severity by rule, the on-call owner, and possible related changes, which it asks Release for (it has no CI or change tools). The card closes when the alert resolves. No review drafts yet. | Same fake systems, plus the hub's own event history | `AlertFired`, `AlertResolved` |
| **Incident orchestrator** (`graphs/incident.py`) | When Ops watch's rule says a sev1 or sev2 alert follows a production change, it composes one incident card from Ops watch's and Release's answers (it has no tools), ranks possible causes by fixed rules and drafts `suggest_rollback` for the on-call person. Ops watch folds its alert card into a link; the Release card links to the incident. | Answers from the specialists only | `IncidentSuspected`, `IncidentClosed` (emitted inside the hub) |

With PR 9 (open), both agents gain a `write` node: Claude words the card, the rules still decide
everything else. Prod validation cards and hub runner result cards come from those tools, not from
an agent.

What is missing:

- `triggers.py` lists EventBridge triggers (`ChangeTicketUpdated`, `PipelineRunFinished`, 08:00 and
  17:00 schedules), but nothing publishes those events and no rules exist in infra.
- `worker.run` always uses `demo_systems(team)`; there are no real connectors.
- `AgentName` already names `quality` and `knowledge`, but no graphs exist. Ops watch exists on
  demo data since 2026-12-05 (`graphs/ops_watch.py`): alert card, on-call owner, and possible
  related changes that it asks Release for. Runbooks, past incidents and review drafts are not
  built.

## The roadmap, in order of payoff

Step 1 comes first. It is built on demo data in PR 11, with its detailed design in
[event-layer.md](event-layer.md), since no pilot team or systems of record are chosen yet (subra,
2026-12-05). Step 2 follows as soon as the pilot team is picked. Every later agent needs both:
events to wake it and real data to read.

### 1. Make them truly ambient: event-driven triggers

**Goal:** agents wake on what happens in the team's systems, not when someone runs them. A failed
build, a deploy, a new alert or a ticket moving puts a fresh card on the canvas within a minute or
two.

**Design** (summary; [event-layer.md](event-layer.md) is the source of truth):

- **Event sources** publish to EventBridge: CI/CD (builds, test runs, deploys), the change system
  (ticket moved), alerting (alert fired, resolved), plus `ReviewDecided` from the hub itself. Where a
  system can't publish, a small poller turns changes into the same events.
- **One normalised event shape** in `teamhub_shared`: `HubEvent` with `type`, `source`, `raw_id`,
  `team`, `ref`, `occurred_at` and `data`. Types are PascalCase: `BuildFailed`, `BuildPassed`,
  `TestRunFinished`, `DeployFinished`, `TicketMoved`, `AlertFired`, `AlertResolved`,
  `ReviewDecided`. Agents never see vendor payloads, so swapping a system of record touches one
  adapter.
- **Routing:** `triggers.py` stays the single list of what wakes which agent. In production,
  EventBridge sends events to one SQS queue, and a long-lived `worker --listen` service reads it and
  starts the right agent for each event's thread. `worker --event FILE` remains for one-off ECS
  RunTask or local runs.
- **Same thread, same story:** events for one change ticket or incident go to the same LangGraph
  thread, so the card updates in place instead of piling up. If the thread is paused on a review, a
  newer event starts a new run that **supersedes** it: the stale proposal (for example a hold) is
  withdrawn and a fresh one is drafted if still needed, rather than waiting for a decision on
  out-of-date facts.
- **Dedupe:** event IDs (`raw_id`) are recorded so a replayed event is ignored. **Debounce** (a burst
  of events for one thread becoming one run) is planned, not built yet.
- **Live canvas:** cards posted by a triggered run reach the canvas over the existing WebSocket.
- **Missed events:** the hourly Release schedule and the 08:00 and 17:00 briefings stay as a safety
  net and catch anything an event missed.

**Audit:** every trigger records `trigger.received` with the event ID, then the run's normal
read, conclude and propose records.

### 2. Connect real data for one pilot team

**Goal:** the Release and Briefing agents read the pilot team's real change tickets, pipelines and
alerts instead of demo data.

**Design:**

- Real read-only connectors implementing the existing protocols in `connectors/base.py`
  (`ChangeSource`, `PipelineSource`, `AlertSource`, `OnCallSource`), plus `IssueSource` for Jira.
- Credentials come from the environment (Secrets Manager into the worker task), never from code.
  The worker role gets read scopes only; the API role gets none of them.
- `worker.run` picks connectors from config per team, with `fake` still the default locally and in
  tests.
- Contract tests per connector against recorded, scrubbed responses. No live calls in CI.
- Start in **shadow mode** for a week: agents run on real data and post to a hidden canvas the team
  can open, so we can tune urgency rules and wording before cards appear on the main canvas.

### 3. Ops watch agent

**Goal:** an alert becomes an incident view in one card: what changed recently, who owns it, the
matching runbook and similar past incidents.

**Design:**

- Wakes on `AlertFired`. Thread ID is the incident ID (or the alert ID until an incident exists).
- Reads: recent deploys and change tickets for the affected service (from step 2), on-call and
  service owner (from the brain's `service_owner` and `on_call_rota` facts), `runbook_link` facts,
  and similar past incidents from OpenSearch over the brain.
- Posts an incident card with the timeline, the "likely related change" with how sure it is, the
  owner and the runbook link. Urgency follows alert severity by rule.
- **Proposes, never acts:** paging someone, posting to an incident channel or suggesting a rollback
  is a Review to the incident owner. Rollback is never executed by the agent.
- Updates the same card as the alert changes, and closes it on `AlertResolved`.

### 4. Quality agent

**Goal:** the team sees test health without digging: prod validation results, flaky tests, and
which change most likely broke a test.

**Design:**

- Wakes on prod validation results ([prod-validation.md](prod-validation.md)), on
  `PipelineRunFinished` with test results, and on a daily schedule for trends.
- **Flaky tests:** a test that both passes and fails on the same commit, or flips across recent
  runs with no related change, is marked flaky by rule. A daily card lists the worst offenders with
  their flip rate.
- **Failure to change:** for a new failure, the agent lists changes deployed since the last green
  run and ranks them by overlap (touched service, files, owner). The card says "likely" and shows
  why; it never assigns blame.
- **Missed runs:** reuses the missed-run check from prod validation, so "the suite didn't run" is a
  card, not silence.
- Proposals (rerun the suite, quarantine a test, open a ticket) are Reviews. A rerun on a laptop goes
  through step 7.

### 5. Knowledge agent

**Goal:** the brain stays full and true without someone curating it by hand.

**Design** (ties to [brain-schema.md](brain-schema.md)):

- Reads chat bar conversations, resolved incidents and review decisions, and **proposes facts**
  using the brain's fixed envelope (type, subject, owner, source, valid-until) and typed data where
  the type fits (`service_owner`, `runbook_link`, `decision`, ...). Unknown kinds go in as `note`.
- Every proposed fact is a Review sent to the fact's owner. Nothing enters the brain unreviewed.
- **"Still true?"** before a fact's `valid_until`, the agent asks its owner to confirm, edit or
  retire it. Unanswered facts are marked stale and agents cite them with a warning.
- Never stores credentials or cardholder data; proposals are scanned before review, the same check
  the `write` node uses.
- The indexer, not the agent, writes to OpenSearch, as the brain design says.

### 6. Tile feedback loop

**Goal:** tiles for recurring problems get better from one occurrence to the next.

**Design:** see the tile feedback loop design (`tile-feedback-loop.md`). In short: a tile's layout
for one problem type is a versioned **recipe**; a scheduled **tile coach** agent reads how people
used and fixed tiles (mostly already in the audit log), proposes a new recipe version as a Review to
a named owner, and each version is measured on time to decision and follow-up questions. This step
needs real usage, so it comes after the agents run on real data for a few weeks.

### 7. Agent-requested local actions

**Goal:** an agent can ask a person's machine to run a check, such as the prod validation suite after
a deploy or a debug script for a failing test, with the person confirming.

**Design** (builds on [hub-runner.md](hub-runner.md)):

- The agent proposes a **named, versioned runner skill** with typed inputs. That proposal is a
  Review: the person (or the pool's owner) approves before anything runs.
- The hub runner executes it and returns the result to the same thread; the agent resumes and
  updates its card.
- Agents can only request skills on an allowlist per agent (e.g. Quality may request
  `prod-validation`, Ops watch may request a named diagnostic). No free-form commands.
- Every request, approval, run and result is audited with the skill version.

How the agents fit together (one contract per agent, tool allowlists and MCP, questions between
agents, the incident orchestrator) is designed in [specialist-agents.md](specialist-agents.md).

## Recommended order

| Phase | Steps | Why this order |
| --- | --- | --- |
| A1 | 1 Triggers on demo data, Release and Briefing (in progress) | Makes the canvas live now; connectors plug in later without changing agents |
| A2 | 2 Real data for the pilot team, shadow mode first | Needs the pilot team and systems of record decided |
| B | 3 Ops watch, 4 Quality | Highest day-to-day value once data flows; Quality reuses prod validation |
| C | 5 Knowledge | Needs real incidents and chats to learn from; makes Ops watch better |
| D | 6 Tile feedback loop, 7 Agent-requested local actions | Need weeks of usage and the production hub runner |

Each step ships as small PRs with tests and an eval in `services/agents/evals` (as `briefing.yaml`
does today), and starts in shadow mode before its cards reach the main canvas.

## Open decisions

These are not decided. Each will be asked one at a time before the step that needs it.

1. **Pilot team.** Which one team goes first.
2. **Systems of record** for that team: change tickets (ServiceNow, Jira or other), CI/CD, alerting,
   on-call.
3. **How events reach the hub:** native EventBridge integrations, webhooks into a small receiver, or
   polling, per system.
4. ~~Approvers per review type.~~ **Decided (subra, 2026-12-05):** release holds go to the release
   manager, rollbacks to the affected team's on-call lead, status-page updates to the incident lead
   (`teamhub_shared.approvers`). Role holders come from a config file for now (decided
   2026-12-05). Still open: paging, brain facts, recipe changes, local runs, and moving role
   holders to a system such as ServiceNow groups.
5. **Agent runtime:** self-hosted LangGraph on ECS vs LangSmith Agent Server. Triggers and threads
   above work with either.
6. **Shadow mode length** and who signs off that cards can go to the main canvas.
7. **Brain owners** for each fact type (needed for step 5).
8. **Change-risk scoring** for the Release and Quality "likely cause" ranking: fixed rules first, or
   a model-assisted score shown as a hint.
9. **Snowflake skills**: which queries agents may use, if any, in the first phases.
