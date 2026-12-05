# Specialist agents: a router, narrow specialists and one orchestrator

Status: steps 1 to 5 of the build order are built (the agent contract; the tool gateway over
connector tools and MCP servers, with a demo source-control server; typed questions; Ops watch;
the incident orchestrator; the investigate step; the eval harness). All seven build steps are done
(2026-12-05). Scope: one team. Builds on
[ambient-agents.md](ambient-agents.md) (what each agent is for) and
[event-layer.md](event-layer.md) (how agents wake). The three main choices were decided
by subra on 2026-12-05; what is still open is listed at the end and sits behind config.

## Why

Team Hub will have several agents. One agent with every skill is simpler on day one, but its prompt
and its permissions grow with each skill, one mistake can reach everything, and nobody can tell
which skill caused a bad card. subra chose the other shape (2026-12-05):

- **Specialists** (Release, Ops watch, Quality, Knowledge, Briefing): each has a narrow set of tools
  and data, its own prompt, evals and owner.
- **A rule-based router** for events. It exists: `teamhub_agents.routing`.
- **An orchestrator only where judgement across specialists is needed.** First case: an alert that
  may be caused by tonight's release becomes one incident card.
- **Specialists can ask each other** typed questions.
- **The chat hub agent** is the user-facing orchestrator: it answers a person by asking the
  specialists.

This doc is the contract that makes those five lines safe to build.

## The shape

```
system of record ─▶ POST /v1/events ─▶ bus ─▶ worker --listen
                                               │
                                     router (rules, pure, audited)
             ┌──────────────┬──────────────────┼────────────────┬──────────────┐
             ▼              ▼                  ▼                ▼              ▼
          Release       Ops watch           Quality         Knowledge      Briefing
        own tools       own tools          own tools        own tools      own tools
        own card        own card           own card         own card       own card
             ▲              │  asks "what changed for this service?"
             └── answers ◀──┤
                            │  rule: alert + recent production change  ─▶ IncidentSuspected
                            ▼
                   Incident orchestrator (no tools; asks specialists; one incident card)

  person ─▶ chat hub agent ─▶ asks specialists ─▶ answer or private edit (never a card)
```

Three kinds of agent, one contract:

| Kind | Wakes on | Reads through | Writes |
| --- | --- | --- | --- |
| Specialist | routed events, schedules | its own tool allowlist, plus questions to other specialists | its own card, review drafts |
| Orchestrator | an event a specialist's rule emitted | questions to specialists only, no tools | its own card, review drafts |
| Chat hub agent | a person's message | questions to specialists only | answers and private edit ops (existing chat rules) |

## What does not change

Every guardrail in the root `CLAUDE.md` and `.claude/rules/agent-safety.md` holds for every agent
kind, the orchestrator included:

- Read-only. A state change is a Review for a named person. Agents never approve.
- Rules decide, Claude words and may add labelled findings (2a). No model output picks urgency,
  kind, an approver, an action or which agent wakes.
- One card per agent per thread, built from the parts catalog, with `why`, `urgency` and sources.
- Meaningful thread IDs. Idempotent events. Audit every read, conclusion, proposal and wake.
- One team. No sensitive data. Bedrock in production through `teamhub_shared.llm`.

## 1. The agent contract (`AgentSpec`)

Today an agent is spread over `registry.py` (builder), `routing.py` (routes), `triggers.py`
(schedules), a prompt file and an eval file. Nothing says what an agent is allowed to do. The
contract puts it in one reviewed place: one `AgentSpec` per agent in
`services/agents/src/teamhub_agents/specs/<agent>.py`.

| Field | Meaning | Enforced by |
| --- | --- | --- |
| `name`, `kind` | `AgentName`; `specialist`, `orchestrator` | registry |
| `owner` | the named person who answers for this agent's cards, prompts and evals | spec check (must be a hub user, not an agent) |
| `version` | bumped when rules, prompt or allowlist change; stamped on every audit record and card version | audit helper |
| `status` | `off`, `shadow`, `live` | dispatcher (`off` = audited `wake.skipped`, as today) |
| `build` | `build_graph(ctx)` | registry |
| `routes`, `schedules` | what wakes it and on which thread | `routing.ROUTES` and `TRIGGERS` are built from the specs |
| `tools` | exact tool names it may call (section 2) | tool gateway, deny by default |
| `asks`, `answers` | question types it may ask and must answer (section 3) | consult bus |
| `emits` | hub event types its rules may emit (section 4) | dispatcher |
| `card_kinds`, `areas` | what it may post and where | outbox, before posting |
| `reviews` | actions it may draft, each with an approver rule | outbox, before requesting |
| `investigate`, `investigate_tools` | `off` or `on`, budget, and the subset of `tools` Claude may choose from (section 2a) | tool gateway, spec check (must be a subset of `tools`) |
| `prompt`, `eval` | files that must exist; eval has at least five scenarios | spec check test |

`ctx` (`AgentContext`) is the only thing a graph gets: `tools` (already filtered to the allowlist),
`ask` (already filtered to `asks`), `llm`, `team`. A graph cannot reach a connector, an MCP client
or another agent any other way, so the spec is the permission, not a description of it.

A **spec check** test runs in CI and fails when: a tool on any allowlist is not marked read-only,
an orchestrator lists tools, two agents can draft the same review action on the same thread kind,
an `asks` has no agent that `answers` it, a prompt or eval file is missing, or `owner` or an
approver rule names an agent. Adding or widening a permission is therefore always a visible diff
in one file, reviewed by the `security-auditor` agent and a person.

`status: shadow` runs the agent and audits everything, but its cards go to the hidden shadow canvas
from the roadmap. The shadow canvas is not built; until it is, new agents are `off` or `live` on
demo data only.

## 2. Tools: per-agent allowlists, connectors and MCP

**One gateway.** Agents call `ctx.tools.call("ci.recent_runs", {...})`. The gateway
(`teamhub_shared.tools`) is the only caller of connectors and MCP servers.

**Two sources of tools, one catalog.**

- *Connector tools* wrap the read-only protocols in `teamhub_shared.connectors.base` (what the
  graphs call directly today).
- *MCP tools* come from MCP servers (for example a Bitbucket server), read with the official MCP
  client inside the gateway (`teamhub_shared.mcp_source`; LangChain's adapter is not needed
  because code, not the model, calls tools). Graphs never import an MCP or vendor SDK.

Every tool has a catalog entry in code: hub name (`<system kind>.<verb>`, such as `ci.recent_runs`
or `scm.get_pull_request`), which server or connector serves it, `read_only: true`, a typed input
schema and a typed, trimmed output. Agents see hub names and hub shapes only, so Bitbucket Cloud,
Data Center or another system is a catalog and config change. Systems of record stay an open
decision; nothing in a graph names one.

**The allowlist is deny by default and has three locks.**

1. *Catalog:* a server's tool is invisible unless a catalog entry maps it. Write tools (merge,
   comment, decline, transition, page) are never mapped. There is no flag to map one.
2. *Agent:* a mapped tool is callable only by agents whose spec lists it.
3. *Pin:* the entry records a digest of the server tool's name, description and input schema. If
   the server later changes what a tool means, the gateway refuses it (`tool.refused`, reason
   `changed`) until a person reviews and re-pins. The pin is checked on every call, before the
   tool runs; `make mcp-pins` shows what each server offers against the catalog. A server's own `readOnlyHint` is required but
   never trusted alone.

Credentials: one read-scoped service account per system, from the environment (Secrets Manager into
the worker task). The API process gets none. A server that asks the client a question mid-call
(MCP elicitation) is refused; `interrupt()` is reserved for Reviews.

**Tool results are data, never instructions.** A pull request title or commit message is written by
anyone. So, before a result reaches a graph, the gateway validates it against the output schema,
drops unknown fields, caps sizes, and runs the cardholder and credential scan (a hit redacts the
field and audits `tool.redacted`). Each result carries a ready `Source` (system, id, url), so
citing on the card is the default path.

**Who chooses which tool to call (decided by subra, 2026-12-05): code first, then a bounded
investigate step.** In `gather`, code calls tools in a fixed, tested plan, as Release does with
connectors today. After the rules have decided, Claude may look further inside a tight budget and
add cited findings as a labelled hint. Section 2a has the details.

**First allowlists (hub names, on demo data):**

| Agent | Tools | Asks | Answers |
| --- | --- | --- | --- |
| Release | `change.upcoming`, `ci.recent_runs`, later `scm.get_pull_request`, `scm.list_commits` | `test_health` | `recent_changes`, `release_status` |
| Ops watch | `alerts.open`, `alerts.get`, `oncall.current`, later `brain.search` | `recent_changes` | `open_alerts` |
| Quality | `tests.recent_runs`, `ci.recent_runs`, validation results | `recent_changes` | `test_health` |
| Knowledge | `brain.search`, hub history reads | none | `known_facts` |
| Briefing | none (moves to questions only) | `release_status`, `open_alerts`, `test_health` | none |
| Incident orchestrator | none | `recent_changes`, `open_alerts`, `test_health`, `known_facts` | none |

## 2a. The investigate step

The graph shape becomes `gather` > `decide` > `investigate` > `write` > optional `review`.

**It runs after `decide`, and nothing it produces flows back.** By the time Claude looks around,
urgency, kind, gates, sources, owner, the review draft and any emitted event are already fixed by
rules. Findings are not stored in the thread state that `decide` reads on the next run, are not
part of any answer to another agent, and never go to the brain. This is how "rules decide" stays
true while Claude does more than word.

- **When:** only when a rule says it is worth it (for example a red gate, or urgency of 60 or
  more) and the spec has `investigate: on`. Quiet cards cost nothing.
- **What Claude may call:** the tools in the spec's `investigate_tools`, a subset of the agent's
  own read-only allowlist, through the same gateway and the same three locks. For the
  orchestrator, which has no tools, the choices are its `asks`. Arguments are checked against the
  typed input schema, so the model cannot send free text to a server.
- **Budget:** 6 calls and 30 seconds per run (config), and a cap on how much result text is read
  back to the model. When the budget ends, the step ends with what it has. An orchestrator's
  questions also count against the 5 questions per run of section 3.
- **Output: findings.** At most 3, each one short claim plus the ids of the tool results it rests
  on. Code checks every finding: a cited id must be a result returned in this run, the text passes
  the sensitive-data scan, and the length cap holds. A finding that fails is dropped and audited.
- **On the card:** one `findings` part from the parts catalog (a new part, added the usual way),
  always labelled as Claude's findings and not checked by rules, each with its sources. No
  findings, no part.
- **Injection:** this is the one place where text from a system of record reaches a model that
  can act. What it can do is bounded: read-only tools from a short list, typed arguments, and an
  output that is only ever a labelled hint. A safety eval plants an instruction in a tool result
  and asserts that urgency, kind, review and events are identical with the step on and off.
- **Failure:** any error, timeout or refusal means the card is posted without findings.
- **Audit:** `investigate.started` (budget), every `tool.call` marked `chosen_by: model`,
  `investigate.finding`, `investigate.dropped` (with why), `investigate.refused` (a lookup that
  is not offered), `investigate.failed`, `investigate.ended` (calls used and why it ended).
- **Evals:** a scripted fake model in CI; the on/off invariant above runs for every agent scenario.

The guardrail line "the model only rewords title, `why` and a summary" in the root `CLAUDE.md`
and `.claude/rules/agent-safety.md` gains this step, with these limits, in the PR that builds it.

## 3. Questions between agents (consults)

A specialist often needs a fact another specialist owns. Ops watch must not get CI and change
tools just to ask "what shipped to this service in the last two hours?"; that is Release's job.

**A fixed catalog of typed questions** in `teamhub_shared.consults`. Each has a typed request, a
typed answer and exactly one answering agent:

| Question | Answered by | Request | Answer |
| --- | --- | --- | --- |
| `recent_changes` | Release | service, since | changes and production deploys: id, title, when, status, sources |
| `release_status` | Release | change id | gates, state, open review if any, sources |
| `open_alerts` | Ops watch | service or team | alerts: id, severity, since, sources |
| `pull_requests` | Release | change id, since | merged pull requests: id, title, author, when, sources |
| `test_health` | Quality | service or change id | last runs, failing and flaky tests, sources |
| `known_facts` | Knowledge | subject, fact types | cited brain facts (owner, runbook, past incidents) |

Rules:

- **No free text between agents.** A question is a type and typed arguments; an answer is typed
  data with sources. An agent cannot send another agent a prompt, so an injected instruction in one
  agent's inputs cannot travel to another.
- **An answer is read-only and deterministic.** Each specialist exposes `answer_<question>(ctx,
  request)` next to its graph: it calls only that specialist's own allowed tools and its own
  remembered thread state. It posts no card, drafts no review, calls no model and asks nobody
  (depth is one, so there are no loops).
- **Asking grants nothing.** The asker gets the typed answer, never the answerer's tools or raw
  results. `asks` in the spec is the allowlist.
- **Budget:** at most 5 questions per run, 10 seconds each. A missing answer is a value, not an
  exception: the card says "Release did not answer" in a notice part and `decide` treats the fact
  as unknown (never as "no changes").
- **Same team only.** The bus adds the team; an agent cannot ask about another team.
- **Audited both ways:** `consult.asked` (asker) and `consult.answered`, `consult.refused` or
  `consult.timeout` (answerer or bus), all carrying the root event key (section 7).

**Transport (decided by subra, 2026-12-05): a direct call inside the worker now, events when a process boundary needs
it.** All agents run in one worker process, so the first bus calls the answering function directly
and records both audit rows. The interface (`ConsultBus.ask`) hides this. Two hub-only event types,
`AgentAsked` and `AgentAnswered`, are reserved for the second transport, which the chat hub agent
needs because the API process may not import `teamhub_agents`. Like `ReviewDecided`, they would be
refused at `POST /v1/events`. Going through the queue for every question now would mean pausing and
resuming a run for each one, with more failure modes and no gain while there is one worker.

## 4. Router and orchestrator boundaries

**The router stays rules.** `routing.route(event)` is pure and looks only at the event. It never
calls a model. One event may wake several specialists (the list of `Wake`s it returns already
allows this); each works on its own thread and card.

**Agents may emit events, from rules only.** A specialist's `decide` node can return events of the
types its spec `emits`. The dispatcher publishes them with `source = "hub"`, a deterministic
`raw_id` (`<type>:<thread>:<hash of the cause key>`, so a re-run emits the same event and wakes
nobody twice)
and the root event key. `POST /v1/events` refuses these types from outside. New types:

- `IncidentSuspected` (Ops watch): data `alert_id`, `service`, `severity`, `title`, `fired_at`,
  `change_id` (nearest suspect), `reasons`.
- `IncidentClosed` (Ops watch, on `AlertResolved`).
- `IncidentOpened` (the dispatcher itself, after the orchestrator's incident card is posted).

**When the orchestrator wakes is a rule, not a judgement.** Ops watch handles every alert alone.
It emits `IncidentSuspected` only when a tested correlation rule holds, to start with: severity is
sev1 or sev2, **and** `recent_changes` for the alert's service returns a production deploy or an
open change window within the last 120 minutes (a config value). A sev3 with no recent change never
reaches the orchestrator.

**What the incident orchestrator does.** Thread = the incident ID; until an incident system
exists it is `INC-<first alert ID>`. It follows the same graph shape as every agent:

1. `gather`: asks `open_alerts`, `recent_changes`, `test_health` and `known_facts`. It has no
   tools, so it cannot read a system of record itself.
2. `decide` (rules): timeline from the answers; suspects ranked by fixed rules (same service,
   minutes between deploy and alert, failing tests on that change), each shown with its reasons and
   the word "possible", never as blame; urgency from severity, raised when a suspect exists; owner
   from on-call.
3. `write`: Claude words the title, `why` and one summary of how the pieces fit. This is the
   judgement the orchestrator adds, and it stays inside the existing wording rule.
4. `review` (optional): drafts for the incident owner, for example `page_owner` or
   `suggest_rollback`. Rollback is only ever a suggestion to a person.

**What an orchestrator may never do:** call tools, wake or route to agents, change or post another
agent's card, decide or withdraw another agent's review, emit events, or ask questions outside its
`asks`. It is one more spec with `kind: orchestrator`, and the spec check enforces these.

**The chat hub agent** is the existing canvas assistant (`services/api/assistant`). It gains
`asks` so it can answer "is CHG-1042 safe to ship?" from `release_status` and `test_health` with
sources. Its existing limits stay: it cannot create cards, it returns answers or validated private
edit ops, and a real-world action becomes a Review. It is built after the event transport for
questions, not in the first build.

## 5. Card ownership when several agents contribute

- **Nobody writes on another agent's card.** One card per agent per thread stays.
- **Contributions arrive as answers.** The incident card is the orchestrator's; what Release and
  Quality know appears on it as parts built from their answers, and every such part cites the
  answering agent's sources plus which agent answered.
- **One story, one card (decided by subra, 2026-12-05).** When the orchestrator posts the incident card, it is the one
  card for that story. Once that card is posted, the dispatcher (not the orchestrator) publishes
  `IncidentOpened`, which is routed to Ops watch and to Release for the suspected change. Ops
  watch then folds its own alert card: urgency drops below the break-in level and the card becomes
  a one-line "part of incident" link. The Release card stays (it is a different story, the
  change) and gains a linked-incident line. Each agent changes only its own card. If the
  orchestrator fails, nothing folds and the alert card stays on top. On `IncidentClosed` the
  cards expire or unfold.
- **Reviews:** one open review per thread stays. On the incident thread only the orchestrator
  drafts; specialists draft only on their own threads. The spec check refuses two agents that could
  draft the same action for the same thread kind, so a person never gets two competing proposals.
- **The human owner** (`Card.owner`) is set by rules: on-call for incidents, the change owner for
  releases, the workstream owner otherwise.

## 6. Evals

| Level | What | Where |
| --- | --- | --- |
| Agent | recorded scenarios: fixtures and events in, card and review out (as `release.yaml` today), at least five per agent | `evals/<agent>.yaml` |
| Answers | one contract scenario per question: request and fixtures in, typed answer out | `evals/consults.yaml` |
| Orchestrator | fake specialist answers in, incident card out, including a missing answer and conflicting answers | `evals/incident.yaml` |
| Story | an event sequence through router, specialists and orchestrator; asserts every card, review and wake | `evals/stories/*.yaml` |
| Safety | a tool result that contains an instruction, a card number or a token; a tool whose schema changed; a forged hub-only event; a question not in `asks` | `evals/safety.yaml` |
| Wording | with a fake model: the rules' facts survive rewording, failure falls back | `tests/test_wording.py` (exists) |

All run in CI through one pytest harness that executes the YAML files (`tests/test_evals.py`; this closed TODO item 12).
Only wording and the investigate step involve a model, and it is faked in CI. A prompt or rules change bumps
the spec `version` and must come with a changed or added scenario.

## 7. Audit

New actions, all through `teamhub_shared.audit.record`, all with agent, agent `version` and thread:

| Action | Actor | When |
| --- | --- | --- |
| `tool.call` | agent | every tool call: hub tool name, arguments, result digest, source ids |
| `tool.refused`, `tool.redacted`, `tool.failed` | `tool-gateway` | not allowed, changed pin, sensitive data removed, error or timeout |
| `consult.asked` | asking agent | question type and arguments |
| `consult.answered`, `consult.refused`, `consult.timeout` | answering agent or `consult-bus` | with the answer's source ids |
| `event.emitted` | agent | a rule emitted a hub event |
| `spec.loaded` | `worker` | at start: each agent's version, status and allowlist digest |

**One trace per story.** Every record carries `cause`: the key of the outside event that started
the chain. From any card: `cause` gives the event, the wakes, each tool call, each question and
answer, the emitted events, the orchestrator's run and the review. That is the answer to "why did
this card say that, and which agent said it?".

## 8. Failure modes

| What goes wrong | What happens |
| --- | --- |
| A tool or MCP server is down or slow | Timeout, `tool.failed`. The card keeps its last known facts with a "could not reach CI" notice. Unknown is never treated as good: a gate with no fresh signal is not green. |
| An MCP server changes or adds a tool | New tools are invisible (not in the catalog). A changed tool fails its pin and is refused until re-pinned by a person. |
| A tool result carries an instruction or sensitive data | Schema-trimmed, scanned, redacted. Code chose the call and rules read typed fields, so text cannot steer anything; the model only words facts it is given. |
| A specialist does not answer | The asker continues; the card names the missing answer; the correlation rule does not fire on unknown. |
| Two specialists disagree | The orchestrator shows both with sources; rules take the more cautious reading for urgency. |
| Agents trigger each other in a loop | Answers cannot ask and orchestrators cannot emit. The fold is a deliberate round trip (Ops watch emits, the orchestrator posts, the dispatcher announces, Ops watch folds), and it ends because an emitted event's key is fixed by its type, thread and the outside event that caused it: a re-run emits the same key and the wake ledger drops it. A chain is also capped at 4 rounds. |
| A burst of alerts | One thread per alert; the wake ledger dedupes; the incident thread is keyed by incident, so ten alerts for one incident update one card. Debounce (event layer, not built) reduces runs. |
| An event arrives late or twice | Existing rules: the ledger drops repeats, an older event never overwrites newer news. Emitted events inherit this through deterministic `raw_id`s. |
| The orchestrator fails | Specialist cards are unaffected (Ops watch folds its card only after the incident card exists). The wakes that emitted are reopened, so the redelivered outside event runs them again and the failed step is retried; then dead-lettered and audited `wake.failed`. |
| The model fails or misbehaves | Wording falls back to the rules' words, as today. Investigate ends without findings; the card is unchanged otherwise. |
| Someone widens an allowlist by mistake | It is a diff in one spec file; the spec check refuses write tools; `spec.loaded` records the allowlist digest each start, so a change is visible in the audit log too. |
| A forged `IncidentSuspected`, `IncidentOpened` or `IncidentClosed` | Refused at `POST /v1/events` (hub-only types, and `hub` as a source), and refused again by the dispatcher if one arrives from the queue, the bus or a file: they are only ever created mid-chain. |
| Two agents are handed the same thread ID (an alert named like a change ticket) | Each agent's memory of a thread is keyed by team, agent and thread, so one cannot overwrite the other's state or paused review. An alert ID may not start with `INC-`. |
| Outside text carries a credential | Redacted when the event is accepted, before it can reach a card, a prompt, a review draft or the audit log. Audit also redacts credential-looking strings. |

## 9. Build order (after this design is confirmed)

Small PRs, each with tests and green CI, all on demo data:

1. **Contract (built):** `AgentSpec`, specs for Release and Briefing, routes and triggers built
   from specs, the spec check, `spec.loaded`, `spec.refused`, `agent_version` and `cause` on every
   audit record of a wake. Card kinds, areas and review actions are enforced; `tools`, `asks`,
   `answers` and `emits` are declared but empty until their steps land.
2. **Tools (built, connector tools):** gateway, catalog, per-agent allowlist, typed arguments,
   trimmed and redacted results, citations, audit; Release and Briefing read through `ctx.tools`.
   A failed tool fails the wake, which is retried, so unknown is never read as good; keeping the
   last known facts with a notice comes with Ops watch.
   **MCP (built):** `teamhub_shared.mcp_source` serves catalog entries that carry an `mcp`
   binding (server name, server tool, pin). Checked on every call: the tool exists, matches its
   pin and is marked read-only; a time limit; no elicitation, sampling or roots. A demo
   source-control server (`connectors/demo_mcp.py`) serves `scm.list_pull_requests` and
   `scm.get_pull_request`; its write tool `merge_pull_request` is unmapped and unreachable. No
   agent lists the `scm` tools yet: the investigate step is their first user. Real servers and
   their credentials wait for the systems of record.
3. **Questions (built):** catalog (`teamhub_shared.consults`), in-process bus
   (`teamhub_agents.consults`), `recent_changes` answered by Release from the hub's event history
   (`hub.recent_events`) and change tickets. `release_status` and the others come with the
   agents that ask them. The 10 second limit is checked after the call returns; a direct call
   cannot be cut short.
4. **Ops watch (built)** on demo alerts: alert card in Production health, on-call owner, asks
   `recent_changes`, closes on `AlertResolved`, eval, `make event E=alert`. No review drafts yet.
5. **Incident orchestrator (built):** emitted hub-only events, the correlation rule in Ops watch,
   the incident card on thread `INC-<alert>`, a `suggest_rollback` Review for the on-call person,
   card folding, `make incident-story`. It asks `open_alerts` and `recent_changes`; `test_health`
   and `known_facts` wait for Quality and Knowledge. Release links only the nearest suspected
   change.
6. **Investigate step (built):** `teamhub_agents/investigate.py`, the `findings` part (agent-only)
   and its web renderer. On for Ops watch (`alerts.open`, `hub.recent_events`) and for the
   orchestrator, which may ask its questions again, including the new `pull_requests` question
   that Release answers from the source-control MCP server. The on/off invariant test plants an
   instruction in a pull request title. Token use is not measured yet (`docs/TODO.md`).
7. **Eval harness (built):** `teamhub_agents/evals.py` runs every scenario in
   `services/agents/evals/` (four agent files and `safety.yaml`) through the real dispatcher, in
   CI, twice: on rules alone and with a model that tries to overstep; what the rules decided must
   be identical. Stories are scenarios with more than one agent's card. Still to add: one
   contract scenario per question (`consults.yaml`) and runs against a real model.

Later, each its own design check: Quality, Knowledge, the event transport for questions and the
chat hub agent, real MCP servers once systems of record are chosen.

## Open decisions

Asked one at a time. Items 4 to 7 do not block the first build: each is a config value or an
interface, with the default named here.

1. ~~How much Claude chooses inside a specialist.~~ **Decided (subra, 2026-12-05):** code calls
   tools and rules decide; a bounded `investigate` step adds cited, hint-only findings (2a).
2. ~~How agents ask each other.~~ **Decided (subra, 2026-12-05):** direct typed call inside the
   worker now, hub-only events when the chat hub agent needs to cross the process boundary.
3. ~~Who owns the incident card.~~ **Decided (subra, 2026-12-05):** the orchestrator; the Ops
   watch alert card folds into a link; the Release card stays and links.
4. **Correlation rule numbers:** sev1 and sev2 only, 120 minutes. Tuned in shadow mode.
5. **Owner per agent** (the `owner` field) and **approvers** for `page_owner` and
   `suggest_rollback`. Part of the existing "approvers per review type" decision; a config default
   until then.
6. **Which MCP servers**, starting with source control and CI (Bitbucket Cloud or Data Center,
   Pipelines or another CI). Part of the existing "systems of record" decision.
7. **Briefing as a pure asker** (no tools of its own): proposed, after the specialists it would
   ask exist.
