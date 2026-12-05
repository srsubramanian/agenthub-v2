---
paths:
  - "migrations/**"
---
# Migration rules

- Plain SQL, numbered `NNNN_description.sql`, forward-only. Never edit a migration that has shipped.
- Every migration must be safe to run twice (`IF NOT EXISTS`) and must not lock large tables
  (`CREATE INDEX CONCURRENTLY` in its own migration).
- `audit_log` is append-only: never add UPDATE/DELETE paths or grants for application roles.
- So is history: `card_versions`, `canvas_events`, `card_notes` and `validation_runs`. Never
  migrate by rewriting or deleting their rows, and keep the `at` / `created_at` timestamps; time
  travel is rebuilt from them. Tables that hold current state (`cards`, `workstreams`,
  `canvas_edits`, `inbox_items`) may be updated, but every change must also land in history.
- Postgres is the source of truth. Do not move data that exists nowhere else into OpenSearch.
- LangGraph checkpointer and Postgres Store tables are created by their own `.setup()`; do not
  hand-write migrations for them.
- No cardholder data columns. Ever.
