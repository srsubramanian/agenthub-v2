---
name: add-agent
description: Add a new ambient agent (LangGraph graph, trigger, eval and wiring) to services/agents. Use when asked to create, scaffold or register a new Team Hub agent.
---
# Add an ambient agent

1. **Name and scope.** Confirm the agent's name (snake_case), what it watches, what wakes it (event or
   schedule) and its outputs (card, notify, question, review). Read `.claude/rules/agent-safety.md`.
2. **Graph.** Copy `services/agents/src/teamhub_agents/graphs/briefing.py` to
   `graphs/<name>.py`. Keep the shape: `gather` (reads through `ctx.tools.call(...)` only; list each tool name in the
   spec's `tools`, and add a new tool to `teamhub_shared.tools.CATALOG` if none fits; a tool served by an MCP server needs an `mcp` binding with a reviewed pin, see `make mcp-pins`) →
   `decide` (rules: urgency, the `why` line, sources, parts from the catalog) → `write` (Claude may
   reword the card through `wording.reword`; the rules' words are the fallback). The graph returns
   `cards`; the worker posts them. If it proposes a state change, add a `review` node after `write`
   that calls `interrupt()` with a `ReviewRequest` for a named person, like `graphs/release.py`.
   The agent never approves and never executes the action.
3. **Spec.** Add `services/agents/src/teamhub_agents/specs/<name>.py` with its `AgentSpec`
   (`docs/specialist-agents.md`) and list it in `specs/__init__.py`. The registry, routes and
   schedules are built from the specs; do not edit them. List only the card kinds, areas and
   review actions the agent needs: the dispatcher refuses anything else.
4. **Trigger.** In the spec: `routes` (event -> meaningful thread: release ID, incident ID or
   change ticket; `docs/event-layer.md`) and `schedules`. One card per agent per thread.
5. **Tests.** Add `services/agents/tests/test_<name>.py` using the fake connectors; cover "nothing to
   report", "one urgent card" and, if relevant, "review approved / rejected".
6. **Eval.** Add `services/agents/evals/<name>.yaml` with at least five scenarios in the format of
   `services/agents/evals/README.md`; `tests/test_evals.py` runs them in CI.
7. **Docs.** Update `services/agents/CLAUDE.md`, the agent table in `docs/ambient-agents.md` and
   `docs/README.md`.
8. Run `uv run pytest services/agents -q` and `make lint`.
