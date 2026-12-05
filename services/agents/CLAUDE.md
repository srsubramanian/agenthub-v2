# services/agents

The agent worker process. Five ambient LangGraph agents are planned (Release, Quality, Ops watch,
Knowledge, Briefing). **Briefing** and **Release** exist and are the only ones in `registry.py`;
the other three are names in `AgentName` with no graph yet (`docs/ambient-agents.md` has the order).
Read `.claude/rules/agent-safety.md` before changing anything here.

Design for what comes next, not built yet: `docs/specialist-agents.md` (one `AgentSpec` per agent,
per-agent tool allowlists and MCP behind a gateway, typed questions between agents, the incident
orchestrator). Do not add tools, MCP clients or agent-to-agent calls outside that design.

## Layout

- `graphs/<agent>.py`: one LangGraph `StateGraph` per agent, built by `build_graph(systems, llm=None)`.
- `registry.py`: agent name → graph builder.
- `routing.py`: the single list of event routes (event -> agent + meaningful thread); one
  EventBridge rule per route. `triggers.py`: schedules, plus the event triggers from the routes.
- `dispatch.py`: one event -> wakes: dedupe with the wake ledger (`ledger.py`), audit
  `trigger.received`, run the graph on the thread, post the card and request or withdraw the review
  (`outbox.py`). `ReviewDecided` resumes the paused run. `sources.py`: local pull or SQS.
- `worker.py`: process entrypoint. `--agent briefing --team X` runs once (schedules);
  `--listen --post-to URL` is the ambient mode; `--event FILE` handles one event.
  See `docs/event-layer.md`.
- `evals/`: recorded scenarios per agent; every agent ships with one.

## Graph shape

`gather` (read-only connector calls, each audited) → `decide` (rules: urgency 0-100, a one-line
`why`, sources, and whether a review is needed) → `write` (Claude may reword the card) → optional
`review` (LangGraph `interrupt()` with a `ReviewRequest`). The graph returns `cards`; the worker
posts them. Builders take `build_graph(systems, llm=None)`.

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
- Use `teamhub_shared.connectors.fake.FakeSystems`; never call real systems in tests.
- For review flows: run until the interrupt, assert the `ReviewRequest`, resume with
  `Command(resume=ReviewDecision(...).model_dump())`, assert the outcome.

## Design guardrails for agents (do not weaken)

- **Agents are read-only.** A graph node only calls read methods on connectors. There is no write
  method to call, and you must not add one. Posting its own card is the one thing an agent writes.
- **A state change is a Review for a named person.** The agent drafts, calls `interrupt()` with a
  `ReviewRequest` and stops. It acts on nothing itself: executing an approved action belongs to a
  separate executor with its own permissions, which is not built.
- **Agents never approve.** No node, tool or worker code may create a `ReviewDecision`, decide a
  review (its own or another agent's), or resume a paused run with anything but the approver's
  decision delivered by the hub as a `ReviewDecided` event. `dispatch._resume` refuses a decision
  that is not from the hub, not by the named approver, or not for the draft now open; keep those
  checks. `approver` is always a hub user, never an agent name.
- **Rules decide, Claude words.** Urgency, kind, gates, sources, owner and the review come from
  `decide`, which stays deterministic and tested. `write` may only change title, `why` and add one
  summary text part, and must fall back to the rules' words on any failure. Never let model output
  choose urgency, an approver or an action.
- **Cards come from the catalog.** Build `parts` from `teamhub_shared.parts` and cite at least one
  `Source` per card. Set `owner` when the subject has one. Do not use `Card.body`.
- **One card per agent per thread.** Update the card for a thread; never post a second one.
- **Audit every read, conclusion and proposal**, and every wake, including
  the ones that were skipped or duplicates.
- **Events** (`docs/event-layer.md`): agents only ever see a normalised `HubEvent`, never a
  vendor payload. Handling is idempotent by event key; an older event never overwrites newer news.
- **One team.** Agents run for one team at a time; no cross-team reads or roll-ups yet.
- **Connectors stay behind `teamhub_shared.connectors.base`** so the systems of record (an open
  decision) can be chosen without touching graphs. Graphs must not import a vendor SDK.
