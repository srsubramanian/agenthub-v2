# packages/shared

Code both processes use: data models, connectors, the audit helper and config. Nothing here may import
`teamhub_api` or `teamhub_agents`.

## Layout

- `models.py`: Pydantic v2 models that cross a boundary: `Card`, `InboxItem`, `ReviewRequest`,
  `ReviewDecision`, `LiveEvent`, `Source`. This is the source of truth for the OpenAPI schema and the
  generated TypeScript types.
- `parts.py`: the card parts catalog (13 parts: stat, sparkline, table, timeline, status_list,
  person, callout, diff, progress, countdown, text, findings, action_bar; `findings` is
  agent-only: edit ops refuse to add or rewrite it) and `compose_parts`, the server check.
  Invalid parts become plain text (the part's own `fallback`, else a neutral line) and are listed in
  `Card.part_issues`; they never reject the card. Cardholder-looking numbers are removed.
- `queries.py`: approved queries a data part may reference (`data_ref`), and the resolver protocol.
- `validation.py`: prod validation logic (pure): match a run to its schedule slot, thread ids, the
  validation card and the "didn't run" card. Its models (`ValidationResult`, `ValidationRun`,
  `ValidationSchedule`, upload grants) live in `models.py`; `parts.scrub` cleans test output.
- Event layer (`docs/event-layer.md`): `HubEvent`, `EventType` and the typed event data live in
  `models.py`; `events.py` has the buses (EventBridge, memory) and the EventBridge envelope helpers;
  `sample_events.py` builds made-up events and is the `make event` CLI.
- `demo.py`: made-up cards for one team (`payments-core`) for local runs. Fake data only.
- `connectors/`: one module per system of record. `base.py` defines read-only protocols;
  `fake.py` holds in-memory fakes for tests and local runs. Real connectors (Jira, CI/CD, change
  management, test results, alerting, Snowflake) are added once the systems of record are confirmed.
- `tools.py`: the tool gateway. `CATALOG` of named, read-only tools with typed arguments and typed
  results; `AgentTools.call` allows only an agent's listed tools, drops unknown fields, redacts
  cardholder data and credentials, returns `Source` citations and audits every call
  (`tool.call`, `tool.refused`, `tool.failed`, `tool.redacted`). Never add a tool that writes.
- `mcp_source.py`: MCP servers as a second source of tools behind the same gateway, and the only
  module that talks MCP. A catalog entry with an `mcp` binding names the server, the server's tool
  and a pin (digest of its name, description and input schema). Every call first checks that the
  tool exists, matches the pin and is marked read-only, then runs it with a time limit; the server
  cannot ask the client anything. A changed tool is refused until a person reviews it and updates
  the pin (`make mcp-pins`). Never map a server's write tool.
  `connectors/demo_mcp.py` is the demo source-control server (fake pull requests).
- `consults.py`: the fixed catalog of typed questions agents may ask each other (request model,
  answer model, the one agent that answers). No free text between agents.
- `audit.py`: `record(actor, action, thread_id, detail)`. Every agent read, conclusion and proposal
  goes through it. Append-only.
- `config.py`: `Settings` from env vars prefixed `TEAMHUB_`.
- `edits.py`: the edit ops a person's chat request may become (`set_title`, `set_urgency`,
  `set_area`, part add/replace/remove, hide/show, `request_action`) and `parse_ops`, the server
  check. `editing.py`: `apply_ops`, pure functions that apply ops to copies of cards.
- `llm.py`: the only way to call Claude (`make_llm`). Bedrock in production, the Anthropic API when
  `TEAMHUB_ENV=local`, `None` otherwise so callers fall back to rules.
- `runner.py`: hub runner skill bundles, digests, the registry and the cards a run becomes.

## Conventions

- Connectors expose **read methods only**. Writes are executed after an approved Review, by a separate
  executor module, never by agent nodes. See `.claude/rules/agent-safety.md`.
- The card frame is fixed (urgency, why, sources, owner, expiry, thread, team, area); agents vary
  only `parts`. Add a part type to the catalog rather than putting free-form data in `body`
  (`Card.body` is legacy and is not rendered; do not add new uses).
- `Card.why` and `Card.urgency` are required. `thread_id` is a release ID, incident ID or change ticket.
- Model changes are API contract changes: run `make types` afterwards.
- Redact before you store: `audit.record` drops keys listed in `audit.REDACT_KEYS` and redacts
  credential-looking strings. `HubEvent` redacts them in outside event data when it is accepted.

Test: `uv run pytest packages/shared -q`

## Design guardrails enforced here (do not weaken)

This package is where most design decisions are enforced, because both processes go through it.
Root `CLAUDE.md` has the full list; these are the ones whose checks live in this folder.

- **Catalog only.** `Part` is a closed, discriminated union with `extra="forbid"` and size limits.
  Never add a part that carries raw HTML, markdown, a URL to fetch or a free-form dict. A new
  visual is a new typed part plus a renderer in `web/`, added through the `add-card-type` skill.
- **Invalid parts never reject and never vanish.** They become plain text and are listed in
  `part_issues`. Keep that behaviour: a bad part must not take a card off the canvas.
- **Data by reference.** `QueryRef` only accepts names in `APPROVED_QUERIES`. Adding a query is a
  reviewed change to `queries.py`; never let a part carry SQL or an endpoint.
- **Card actions are hub-side only.** Nothing in `CardAction` changes a system of record. A
  real-world action is a `ReviewAction` and always becomes a Review.
- **Edit ops are a closed list too.** There is no op that creates a card, and none that changes
  `agent`, `thread_id`, `sources`, `owner` or `kind`. Do not add one. `parse_ops` drops anything
  outside what the person selected and allows one `request_action` per request.
- **Sensitive data guard.** `looks_like_pan` (Luhn) runs on card title and `why`, every part, every
  edit op and every note; `scrub` cleans test and runner output. New models that carry free text
  from outside must call one of them.
- **Reviews name a person.** `ReviewRequest.approver` is a hub user. Never set it to an agent name,
  and never build a path where an agent produces a `ReviewDecision`.
- **Models are local-only outside Bedrock.** `llm.provider` returns `none` for the Anthropic API
  when `env != "local"`. Do not add a second way to call a model.
- **Runner skills are immutable once published.** A fix is a new semver folder; the digest covers
  every file. Requests name `name@version` + digest, never a command.
- **Append-only models** (`CardVersion`, `CanvasEvent`, `ValidationRun`, audit entries) have no
  update path. Keep it that way; a correction is a new row.

Not enforced yet (known gaps, do not rely on them): `Card.sources` may be empty and `Card.owner`
may be `None`; `thread_id` is not checked for being meaningful; `audit.REDACT_KEYS` only matches
exact key names. See the review notes in `docs/README.md`.
