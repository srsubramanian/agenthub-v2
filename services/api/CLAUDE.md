# services/api

The always-on API process: REST for the canvas and inbox, a WebSocket stream of live updates, and an
MCP server so Claude Code and other agents can query the hub. It holds **no** read permissions to
systems of record; those belong to the agent workers.

## Layout

- `main.py`: app factory `create_app()`, router wiring, MCP mount, lifespan.
- `routes/cards.py`: `/v1/cards` (list sorted by urgency, lens filter, pin, internal upsert).
- `routes/teams.py`: `/v1/teams/{team}/canvas` (one snapshot: briefing strip, on-call, areas,
  cards with data refs resolved) and the internal on-call upsert. Snapshot logic is in `canvas.py`.
- `ownership.py` + `routes/teams.py` `/v1/teams/{team}/workstreams`: owned slices of an area. Anyone
  claims an unowned one (`/claim`, at once; the lead in `TEAMHUB_TEAM_LEADS` gets an inbox notice
  and can `/release` it). Sharing an edit to a card in someone else's workstream is refused (403).
- `routes/parts.py`: `/v1/catalog/parts` and `/v1/catalog/queries`, so agents can learn the catalog.
- Chat-requested reviews get their approver from `teamhub_shared.approvers` (the team's on-call
  schedule from the store, then config), not from the card owner; only paging still uses the owner.
- `routes/reviews.py`: `/v1/reviews/{thread_id}/decision`: only the named approver decides. Assistant
  reviews resume in the API; agent reviews go back to the worker as a `ReviewDecided` event.
  Internal: `PUT|DELETE /v1/reviews/{thread_id}/request` (worker asks for or withdraws a review; one
  open review per thread, a different draft supersedes).
- `routes/events.py` + `events.py`: the event layer's front door (`docs/event-layer.md`).
  `POST /v1/events` stores each `HubEvent` once by key, audits and publishes (local queue or
  EventBridge); `GET /v1/events/pull` is the local worker queue (env=local only).
- `POST /v1/cards` from an agent updates that agent's existing card for the thread (one card per
  agent per thread).
- `routes/teams.py` also has `POST /v1/teams/{team}/ask` (chat bar and click-and-ask) and
  `GET /v1/teams/{team}/events` (append-only canvas history).
- `routes/edits.py`: `/v1/edits/{id}/keep|share|discard|undo`. Logic in `editing.py`: edits start
  private (only the author sees a kept edit), share writes new card versions, undo writes the
  previous version back as a newer one. History is never rewritten.
- `assistant/`: the canvas assistant, a LangGraph run (`plan` -> `check` -> optional `review`
  interrupt). `models.py` uses Claude via `teamhub_shared.llm` (Bedrock in production, the
  Anthropic API locally, `docs/claude-locally.md`), else offline keyword rules. Prompt in `assistant/prompts/`. The server validates every
  op (`teamhub_shared.edits`); real-world actions become review inbox items, never direct.
- `routes/cards.py` also: pin/unpin, notes (straight to team), `/versions` (card history).
- `routes/inbox.py`: `/v1/inbox/{person}`.
- `routes/validation.py`: prod validation (`docs/prod-validation.md`): `/v1/validation/uploads`
  (presigned S3 PUTs), `/results` (the Playwright reporter posts a run; becomes a card), `/runs`,
  `/check-missed` (schedule-driven "didn't run" cards), `/artifacts?key=` (redirect to a fresh
  presigned GET). `artifacts.py`: S3 signing with the ECS task role, fake store for local runs.
- `routes/runner.py`: hub runner (`docs/hub-runner.md`): `/v1/runner/ws` (runners connect out and
  say hello with the skill versions they hold), `POST /requests` (pins `name@version` + digest,
  default version from `runner-skills/registry.json`), `/skills`, `/runners`. `runner_hub.py` keeps
  the connections (one process only). Cards and the registry live in `teamhub_shared.runner`.
- `ws.py`: `/v1/live` WebSocket; sends `LiveEvent` envelopes.
- `mcp_server.py`: read-only MCP tools (`list_cards`, `get_card`, `get_canvas`,
  `card_parts_catalog`) mounted at `/mcp`.
- `store.py`: the async `Store` interface and `MemoryStore` (used when `TEAMHUB_DATABASE_URL` is unset).
  `pg_store.py`: `PostgresStore` and the async audit sink. `migrate.py` applies `migrations/`
  (automatically at start-up unless `TEAMHUB_AUTO_MIGRATE=false`). With a database the assistant's
  LangGraph runs use `AsyncPostgresSaver`, so a review can wait for hours.
- `deps.py`: `StoreDep`, `AssistantDep`, `UserDep` (the `X-Teamhub-User` stand-in).
- `export_openapi.py`: prints the OpenAPI schema (used by `make types`).

## Conventions

- Models come from `teamhub_shared.models`; declare `response_model` on every route.
- Routes are `async`; inject dependencies with `Depends` (`get_store`), never module globals in handlers.
- Version under `/v1`; changes are additive. After a contract change run `make types`.
- Every state-changing endpoint writes `audit.record(...)` with the caller's identity.
- Auth: the portal shell's SSO token (OIDC) will be verified in a dependency; until it lands, the
  `X-Teamhub-User` header stands in. Do not ship that header to production.
- MCP tools are read-only or create Reviews; they never change external systems.

Local runs seed made-up cards for one team (`TEAMHUB_DEMO_DATA=false` turns it off; tests pass
`create_app(seed=False)`).

Run: `make api` then open http://localhost:8000/docs. Test: `uv run pytest services/api -q`.
Set `TEAMHUB_TEST_DATABASE_URL` to a scratch database to run the edit tests against Postgres too
(its public schema is wiped).

## Design guardrails for the API (do not weaken)

- **The server is where the design is enforced.** Never trust the web app, the model or an agent
  to follow a rule: validate here. Cards go through `Card` (catalog check), chat edits through
  `parse_ops` + `apply_ops`, events through `HubEvent`.
- **Chat edits start private.** `ask` returns a preview and changes nothing. Only `keep`, `share`,
  `discard` and `undo` move an edit. Keep, share and discard are for its author only, and `share`
  is refused (403) on cards in a workstream someone else owns. Never add a route that applies a
  chat request straight to the team canvas.
- **Chat cannot create cards.** The assistant returns edit ops only. Do not give it a card-creating
  op, tool or route.
- **Real-world actions become Reviews.** A `request_action` op puts an inbox item with a named
  approver in front of a person and pauses the run on `interrupt()`. No route calls a system of
  record.
- **Only the named approver decides a review**, and the decider is always a signed-in person. No
  agent, MCP tool or internal endpoint may post a decision.
- **History is append-only.** Every write to `cards` also inserts a `card_versions` row in the same
  transaction, and every visible change appends to `canvas_events`. Undo writes the earlier version
  back as a newer one. Never `UPDATE` or `DELETE` rows in `card_versions`, `canvas_events`,
  `card_notes`, `validation_runs` or `audit_log`. Both stores (`MemoryStore`, `PostgresStore`) must
  behave the same; run the edit tests against Postgres when you touch either.
- **Postgres is the source of truth.** OpenSearch (when the brain is built) is written only by an
  indexer and can be rebuilt from Postgres. No route reads something that exists only in the index.
- **The API holds no credentials for systems of record.** Data refs resolve through a
  `QueryResolver`; the only AWS access is signing S3 URLs with the task role
  (`artifacts.py`: short TTLs, SSE-KMS required on PUT, keys under the team's prefix).
- **Hub runner:** runners connect out to `/v1/runner/ws`; the API never connects in. A request
  pins `name@version` + digest from the registry, goes only to the requester's own runner, and a
  result is trusted only for a confirmed request with the same pinned skill.
- **MCP tools stay read-only.**

Stand-ins that must not reach production as they are: the `X-Teamhub-User` header (anyone can
claim to be anyone), the shared ingest and runner tokens, and the "Internal:" routes with no
caller check (`POST /v1/cards`, `PUT /v1/teams/{team}/on-call`, `PUT /v1/teams/{team}/workstreams`,
`PUT|DELETE /v1/reviews/{thread_id}/request`). `POST /v1/events` refuses `ReviewDecided` (403):
only `routes/reviews.py` creates it, after checking the approver. Keep that refusal.
`GET /v1/inbox/{person}` returns any person's inbox. Do not build features that assume these are safe.
