# services/agents

The agent worker process: five ambient LangGraph agents (Release, Quality, Ops watch, Knowledge,
Briefing). Phase 1 ships **Briefing** and **Release** only; the others are registered as stubs.
Read `.claude/rules/agent-safety.md` before changing anything here.

## Layout

- `graphs/<agent>.py`: one LangGraph `StateGraph` per agent, built by `build_graph(systems)`.
- `registry.py`: agent name → graph builder.
- `triggers.py`: EventBridge event patterns and schedules, and how each maps to a `thread_id`.
- `worker.py`: process entrypoint. `python -m teamhub_agents.worker --agent briefing --team X`.
  In ECS it is started by EventBridge with the same arguments.
- `evals/`: recorded scenarios per agent; every agent ships with one.

## Graph shape

`gather` (read-only connector calls, each audited) → `decide` (urgency 0-100 and a one-line `why`) →
optional `review` (LangGraph `interrupt()` with a `ReviewRequest`) → `emit` (cards, inbox items).

- Thread ID = release ID, incident ID or change ticket; pass it as `config["configurable"]["thread_id"]`
  so every event about one thing lands in one thread.
- Checkpointer: `InMemorySaver` locally and in tests; `PostgresSaver` on Aurora in production
  (`pip install teamhub-agents[aws]`), so runs can pause for hours awaiting review.
- Long-term memory: LangGraph Postgres Store, namespaced `(team, agent)`.
- Models: Bedrock via `langchain-aws`, model ID from `Settings.bedrock_model_id`. The skeleton's
  `decide` nodes are deterministic rules; put LLM calls behind a function you can fake in tests.

## Testing

- `uv run pytest services/agents -q`
- Use `teamhub_shared.connectors.fake.FakeSystems`; never call real systems in tests.
- For review flows: run until the interrupt, assert the `ReviewRequest`, resume with
  `Command(resume=ReviewDecision(...).model_dump())`, assert the outcome.
