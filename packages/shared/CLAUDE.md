# packages/shared

Code both processes use: data models, connectors, the audit helper and config. Nothing here may import
`teamhub_api` or `teamhub_agents`.

## Layout

- `models.py`: Pydantic v2 models that cross a boundary: `Card`, `InboxItem`, `ReviewRequest`,
  `ReviewDecision`, `LiveEvent`, `Source`. This is the source of truth for the OpenAPI schema and the
  generated TypeScript types.
- `parts.py`: the card parts catalog (12 parts: stat, sparkline, table, timeline, status_list,
  person, callout, diff, progress, countdown, text, action_bar) and `compose_parts`, the server check.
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
- `audit.py`: `record(actor, action, thread_id, detail)`. Every agent read, conclusion and proposal
  goes through it. Append-only.
- `config.py`: `Settings` from env vars prefixed `TEAMHUB_`.

## Conventions

- Connectors expose **read methods only**. Writes are executed after an approved Review, by a separate
  executor module, never by agent nodes. See `.claude/rules/agent-safety.md`.
- The card frame is fixed (urgency, why, sources, owner, expiry, thread, team, area); agents vary
  only `parts`. Add a part type to the catalog rather than putting free-form data in `body`.
- `Card.why` and `Card.urgency` are required. `thread_id` is a release ID, incident ID or change ticket.
- Model changes are API contract changes: run `make types` afterwards.
- Redact before you store: `audit.record` drops keys listed in `audit.REDACT_KEYS`.

Test: `uv run pytest packages/shared -q`
