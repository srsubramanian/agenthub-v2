# To do

Open items from the 2026-12-05 progress review, parked to work on later. Numbers match the review.
Remove a line in the PR that fixes it, and update "Known gaps" in [README.md](README.md) too.

## Small

**Who can call what**
- [ ] 2. Internal routes check no caller: `POST /v1/cards`, `PUT /v1/teams/{team}/on-call`,
  `PUT /v1/teams/{team}/workstreams`, `PUT|DELETE /v1/reviews/{thread_id}/request`. Add one
  internal-caller token check, built like the ingest tokens (required outside local).
- [ ] 3. `X-Teamhub-User` can be set by anyone. Until real sign-in, accept it only when
  `TEAMHUB_ENV=local`. `GET /v1/inbox/{person}` should return only the caller's own inbox.
- [ ] 5. Anyone can undo a shared edit. Limit undo to the author, the workstream owner and the lead.

**Card and history rules**
- [ ] 6. Require at least one source on every card an agent posts. Decide what a card with no owner
  falls back to.
- [ ] 7. Remove the legacy free-form `Card.body`; move the Briefing agent's data into catalog parts.
- [ ] 8. Refuse a `ReviewRequest.approver` that is an agent name.
- [ ] 9. Make append-only a database rule: a trigger that refuses `UPDATE` and `DELETE` on
  `card_versions`, `canvas_events`, `card_notes`, `validation_runs` and `audit_log`; write a history
  row for each inbox status change.
- [ ] 13. Audit redaction: match key fragments (not only exact names), walk lists, scrub values.

**Tidy-ups**
- [ ] 17. Dockerfile: install the extras (no `boto3`, Bedrock client or Postgres checkpointer
  today), copy `runner-skills/`, pin the `uv` image, run as a non-root user.
- [ ] 18. `.env.example` lists `AWS_REGION`; the settings read `TEAMHUB_AWS_REGION`.
- [ ] 19. Add `tile-feedback-loop.md` to `docs/` (referenced by `ambient-agents.md`).
- [ ] The worker's `CHECKPOINT_TYPES` misses `Area`, `Status`, `Tone` and `CardAction`, so a
  restored paused run logs "Blocked deserialization" for them.

**Agent framework (from the 2026-12-05 security check of the specialist agents)**
- [ ] A `ReviewDecided` put straight on the queue or bus (not through the API) is trusted if it
  names the hub, the approver and the open draft. Have the worker check the decision against the
  hub's review record, or have the API sign it. Needs queue or bus write access to exploit.
- [ ] `hub.recent_events` lets an agent read any outside event type. Add allowed types per agent.
- [ ] Make `AgentTools` and `AgentAsk` closed objects (no reachable gateway or bus), and add a CI
  check that graphs never touch `_backends`, `_bus` or `tools_for`.
- [ ] MCP: one short connection per tool call today (fine in memory). For real servers add the
  HTTP transport with a read-scoped service account from the environment, reuse connections, and
  map `team` to the server's own project or repository names in config.
- [ ] `POST /v1/cards` has no caller check (item 2 above), so a caller who reaches the API can
  post a card with a `findings` part that no investigate step wrote. Closed by the caller check.
- [ ] Investigate step: measure and cap tokens per run (today: calls, seconds and result size),
  and try it against a real model on demo data before the pilot.
- [ ] Accept events only for known teams (one team today; `team` comes from the event).
- [x] Emitted events live in the dispatcher's memory during a chain. Now kept in the worker's
  outbox (`agent_outbox`) with the run's card and review, and delivered until they land; a thread
  runs one wake at a time (`docs/event-layer.md`, "More than one worker").

## Medium

- [ ] 10. Save the resolved values of data refs with each card version, so old versions show the
  numbers of their time. Needed before time travel.
- [x] 12. Run the agent evals: a pytest harness that executes `services/agents/evals/*.yaml`
  (`teamhub_agents/evals.py`, `tests/test_evals.py`). Still open: `consults.yaml`, one contract
  scenario per question.
- [ ] 14. Share live updates and runner connections across API instances (Postgres `LISTEN/NOTIFY`).

## Waiting on a decision

- [ ] Real sign-in (SSO): depends on portal shell or standalone.
- [ ] The executor for approved actions: approvers per review type are decided and routed
  (`teamhub_shared.approvers`); the executor itself is still to build.
- [ ] Who approves `page_on_call`. Approver role holders come from a config file for now
  (decided 2026-12-05); moving them to a system such as ServiceNow groups is a later decision.

## Done

- [x] 1. Forged review decisions refused (PR 13).
- [x] 4. CI on every pull request (PR 13).
- [x] 15, 16, 20. `make install` extras, lint failure, stale doc lines (PR 13).
