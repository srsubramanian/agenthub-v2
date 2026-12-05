# packages/shared

Code both processes use: data models, connectors, the audit helper and config. Nothing here may import
`teamhub_api` or `teamhub_agents`.

## Layout

- `models.py`: Pydantic v2 models that cross a boundary: `Card`, `InboxItem`, `ReviewRequest`,
  `ReviewDecision`, `LiveEvent`, `Source`. This is the source of truth for the OpenAPI schema and the
  generated TypeScript types.
- `connectors/`: one module per system of record. `base.py` defines read-only protocols;
  `fake.py` holds in-memory fakes for tests and local runs. Real connectors (Jira, CI/CD, change
  management, test results, alerting, Snowflake) are added once the systems of record are confirmed.
- `audit.py`: `record(actor, action, thread_id, detail)`. Every agent read, conclusion and proposal
  goes through it. Append-only.
- `config.py`: `Settings` from env vars prefixed `TEAMHUB_`.

## Conventions

- Connectors expose **read methods only**. Writes are executed after an approved Review, by a separate
  executor module, never by agent nodes. See `.claude/rules/agent-safety.md`.
- `Card.why` and `Card.urgency` are required. `thread_id` is a release ID, incident ID or change ticket.
- Model changes are API contract changes: run `make types` afterwards.
- Redact before you store: `audit.record` drops keys listed in `audit.REDACT_KEYS`.

Test: `uv run pytest packages/shared -q`
