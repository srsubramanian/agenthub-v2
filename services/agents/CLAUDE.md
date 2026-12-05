# services/agents

The agent worker process: five ambient LangGraph agents (Release, Quality, Ops watch, Knowledge,
Briefing). Phase 1 ships **Briefing** and **Release** only; the others are registered as stubs.
Read `.claude/rules/agent-safety.md` before changing anything here.

## Layout

- `graphs/<agent>.py`: one LangGraph `StateGraph` per agent, built by `build_graph(systems)`.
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

`gather` (read-only connector calls, each audited) → `decide` (urgency 0-100 and a one-line `why`) →
optional `review` (LangGraph `interrupt()` with a `ReviewRequest`) → `emit` (cards, inbox items).

- Thread ID = release ID, incident ID or change ticket; pass it as `config["configurable"]["thread_id"]`
  so every event about one thing lands in one thread. Graph state persists across runs of a thread:
  the triggering event arrives as `state["event"]`; keep what later runs need (e.g. latest signal
  per gate, with its time, so an older event never overwrites newer news).
- Checkpointer: `InMemorySaver` locally and in tests; `PostgresSaver` on Aurora in production
  (`pip install teamhub-agents[aws]`), so runs can pause for hours awaiting review.
- Long-term memory: LangGraph Postgres Store, namespaced `(team, agent)`.
- Models: `teamhub_shared.llm.make_llm(settings)`: Bedrock in production, the Anthropic API locally
  (`docs/claude-locally.md`), `None` with neither. `decide` nodes stay deterministic rules; the
  `write` node (`wording.py`, prompt in `prompts/`) only lets Claude reword the card and falls back
  to the rules' words on any failure. Fake the model in tests (`tests/test_wording.py`).

## Testing

- `uv run pytest services/agents -q`
- Use `teamhub_shared.connectors.fake.FakeSystems`; never call real systems in tests.
- For review flows: run until the interrupt, assert the `ReviewRequest`, resume with
  `Command(resume=ReviewDecision(...).model_dump())`, assert the outcome.
