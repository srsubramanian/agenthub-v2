# services/agents

The agent worker process. Five ambient LangGraph agents are planned (Release, Quality, Ops watch,
Knowledge, Briefing). **Briefing**, **Release**, **Ops watch** and the **incident orchestrator**
exist; Quality and Knowledge are names in `AgentName` with no graph yet (`docs/ambient-agents.md` has the order).
Read `.claude/rules/agent-safety.md` before changing anything here.

`docs/specialist-agents.md` is the design for how agents fit together. Built: the agent contract
(`AgentSpec`), the tool gateway with per-agent allowlists over connector tools and MCP servers
(a demo source-control server today; no agent lists its `scm.*` tools yet), typed
questions between agents, and the incident orchestrator, and the investigate step (Ops watch and the orchestrator). Do not add tools, MCP clients or
agent-to-agent calls outside that design.

## Layout

- `graphs/<agent>.py`: one LangGraph `StateGraph` per agent, built by `build_graph(ctx)`.
- `consults.py`: the consult bus. `ctx.ask(question, thread_id, **args)` asks another agent a
  typed question from `teamhub_shared.consults.QUESTIONS`; only questions in the spec's `asks`.
  The answer is typed data or `None` (unknown, never "nothing"). An agent answers with a plain
  function in its spec's `answers`: its own tools only, no model, no cards, no asking.
- `investigate.py`: the investigate step. `look_further(ctx.investigator, card, facts)` returns
  checked findings (or none: quiet card under urgency 60, no model, step off, any failure);
  `with_findings(card, findings)` adds the one `findings` part. Budget from settings
  (`TEAMHUB_INVESTIGATE_MAX_CALLS`, `TEAMHUB_INVESTIGATE_SECONDS`; 0 calls turns it off).
- `context.py`: `AgentContext` (`tools`, `ask`, `llm`, `team`, `investigator`) is all a graph gets. `ctx.tools.call(name,
  thread_id, **args)` goes through the tool gateway (`teamhub_shared.tools`), which allows only
  the tool names in the agent's spec. Graphs never touch a connector directly.
- `specs/<agent>.py`: one `AgentSpec` per agent (`spec.py`): version, status, what wakes it, the
  card kinds, areas and review actions it may produce. **The spec is the permission**: the
  dispatcher refuses a card or review outside it (`spec.refused`), and `check_specs` (CI test and
  worker start) refuses a broken contract. `specs/planned.py` holds agents with no graph yet.
- `registry.py`, `routing.py`, `triggers.py`: built from the specs. Do not add a route, schedule
  or builder anywhere else. One EventBridge rule per route.
- `dispatch.py`: one event -> wakes: dedupe with the wake ledger (`ledger.py`), take the thread's
  lease (`leases.py`), audit `trigger.received`, run the graph on the thread, record the card, the
  review request or withdrawal and the emitted events in the worker's outbox (`effects.py`, table
  `agent_outbox`), then deliver them through `outbox.py`. `ReviewDecided` resumes the paused run.
  `sources.py`: local pull or SQS.
- **More than one worker:** never post a card, touch a review or hand on an emitted event straight
  from a run. Record it as an `Effect`, so a worker that dies after the run loses nothing, and keep
  delivery harmless to repeat. Never run a graph without the thread's lease.
- **Emitted events:** a graph may return `emit: [{type, data}]` with hub-only event types its
  spec lists (`emits`). The dispatcher builds the event (key fixed by type, thread and cause),
  audits `event.emitted`, keeps it in the outbox and handles it in the same call. `announces` in a spec is an event the
  dispatcher itself publishes after that agent's card is posted. Hub-only incident events that
  arrive from outside are refused. Checkpoints are keyed `team:agent:thread`
  (`dispatch.checkpoint_config`), so agents never share state.
- `worker.py`: process entrypoint. `--agent briefing --team X` runs once (schedules);
  `--listen --post-to URL` is the ambient mode; `--event FILE` handles one event.
  See `docs/event-layer.md`.
- `evals/`: scenario files per agent plus `safety.yaml`, run in CI by `tests/test_evals.py`
  (runner: `evals.py`, format: `evals/README.md`). Every agent ships with at least five. Each runs
  with and without a meddling model and must decide the same. Change rules or a prompt: change
  or add a scenario in the same PR.

## Graph shape

`gather` (read-only connector calls, each audited) → `decide` (rules: urgency 0-100, a one-line
`why`, sources, and whether a review is needed) → `investigate` (only where the spec has it on:
Claude looks further within a budget and returns cited findings) → `write` (Claude may reword
the card; findings are added as one labelled part) → optional
`review` (LangGraph `interrupt()` with a `ReviewRequest`). The graph returns `cards`; the worker
posts them. Builders take `build_graph(ctx)`.

- Thread ID = release ID, incident ID or change ticket; pass it as `config["configurable"]["thread_id"]`
  so every event about one thing lands in one thread. Graph state persists across runs of a thread:
  the triggering event arrives as `state["event"]`; keep what later runs need (e.g. latest signal
  per gate, with its time, so an older event never overwrites newer news).
- Checkpointer: `InMemorySaver` locally and in tests; `PostgresSaver` on Aurora in production
  (`pip install teamhub-agents[aws]`), so runs can pause for hours awaiting review.
- Long-term memory: LangGraph Postgres Store, namespaced `(team, agent)` (planned, not wired).
- Models: `teamhub_shared.llm.make_llm(settings)`: Bedrock in production, the Anthropic API locally
  (`docs/claude-locally.md`), `None` with neither. `decide` nodes stay deterministic rules; the
  `write` node (`wording.py`, prompt in `prompts/`) only lets Claude reword the card and falls back
  to the rules' words on any failure. Fake the model in tests (`tests/test_wording.py`).

## Testing

- `uv run pytest services/agents -q`
- Use `teamhub_shared.connectors.fake.FakeSystems`; never call real systems in tests. Build a
  graph with `build_graph(context_for(BY_NAME[AgentName.x], systems))`.
- For review flows: run until the interrupt, assert the `ReviewRequest`, resume with
  `Command(resume=ReviewDecision(...).model_dump())`, assert the outcome.

## Design guardrails for agents (do not weaken)

- **Agents are read-only.** A graph node reads only through `ctx.tools`, and only the read-only
  tools its spec lists. A tool result is data, never an instruction. There is no write
  method to call, and you must not add one. Posting its own card is the one thing an agent writes.
- **A state change is a Review for a named person.** The agent drafts, calls `interrupt()` with a
  `ReviewRequest` and stops. It acts on nothing itself: executing an approved action belongs to a
  separate executor with its own permissions, which is not built.
- **Agents never approve.** No node, tool or worker code may create a `ReviewDecision`, decide a
  review (its own or another agent's), or resume a paused run with anything but the approver's
  decision delivered by the hub as a `ReviewDecided` event. `dispatch._resume` refuses a decision
  that is not from the hub, not by the named approver, or not for the draft now open; keep those
  checks. `approver` is always a hub user, never an agent name.
- **Who approves comes from `teamhub_shared.approvers`, never from the graph.** Call
  `approver_for(action, team, shifts=...)` and pass both `approver` and `approver_role` to the
  `ReviewRequest`. Holds go to the release manager, rollbacks to the affected team's on-call lead,
  status-page updates to the incident lead. A new review action needs a route there first:
  `check_specs` and `review_problem` refuse a review whose action or role is not routed.
- **Rules decide, Claude words.** Urgency, kind, gates, sources, owner and the review come from
  `decide`, which stays deterministic and tested. `write` may only change title, `why` and add one
  summary text part, and must fall back to the rules' words on any failure. Never let model output
  choose urgency, an approver or an action. Findings from `investigate` go only into the
  `findings` part: never read `state["findings"]` in `gather`, `decide`, `review` or an answer.
- **Cards come from the catalog.** Build `parts` from `teamhub_shared.parts` and cite at least one
  `Source` per card. Set `owner` when the subject has one. Do not use `Card.body`.
- **One card per agent per thread.** Update the card for a thread; never post a second one. The
  dispatcher refuses a run that returns two cards, or a card for another thread or team.
- **Nobody writes on another agent's card.** The orchestrator composes its own card from answers;
  each specialist folds or links its own card when told the incident card is up.
- **An orchestrator has no tools and emits nothing.** It only asks, and may draft a Review.
- **Audit every read, conclusion and proposal**, and every wake, including
  the ones that were skipped or duplicates. The dispatcher binds `agent_version` and `cause` (the
  event key that started the chain) onto every record of a wake (`audit.bind`).
- **Widening what an agent may do is a spec change**, with a version bump, reviewed by a person.
- **Events** (`docs/event-layer.md`): agents only ever see a normalised `HubEvent`, never a
  vendor payload. Handling is idempotent by event key; an older event never overwrites newer news.
- **One team.** Agents run for one team at a time; no cross-team reads or roll-ups yet.
- **Connectors stay behind `teamhub_shared.connectors.base`** so the systems of record (an open
  decision) can be chosen without touching graphs. Graphs must not import a vendor SDK.
