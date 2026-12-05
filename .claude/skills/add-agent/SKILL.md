---
name: add-agent
description: Add a new ambient agent (LangGraph graph, trigger, eval and wiring) to services/agents. Use when asked to create, scaffold or register a new Team Hub agent.
---
# Add an ambient agent

1. **Name and scope.** Confirm the agent's name (snake_case), what it watches, what wakes it (event or
   schedule) and its outputs (card, notify, question, review). Read `.claude/rules/agent-safety.md`.
2. **Graph.** Copy `services/agents/src/teamhub_agents/graphs/briefing.py` to
   `graphs/<name>.py`. Keep the shape: `gather` (read-only connector calls + audit) →
   `decide` (score urgency, write the `why` line) → `emit` (cards / inbox items). If it proposes a
   state change, add a `review` node that calls `interrupt()` with a `ReviewRequest`, like
   `graphs/release.py`.
3. **Register** the builder in `services/agents/src/teamhub_agents/registry.py`.
4. **Trigger.** Add the event pattern or schedule to `services/agents/src/teamhub_agents/triggers.py`
   with a thread-ID rule (release ID, incident ID or change ticket).
5. **Tests.** Add `services/agents/tests/test_<name>.py` using the fake connectors; cover "nothing to
   report", "one urgent card" and, if relevant, "review approved / rejected".
6. **Eval.** Add `services/agents/evals/<name>.yaml` with at least five recorded scenarios and the
   expected card titles and urgency bands.
7. Run `uv run pytest services/agents -q` and `make lint`.
