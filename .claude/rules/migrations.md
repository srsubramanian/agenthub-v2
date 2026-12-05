---
paths:
  - "migrations/**"
---
# Migration rules

- Plain SQL, numbered `NNNN_description.sql`, forward-only. Never edit a migration that has shipped.
- Every migration must be safe to run twice (`IF NOT EXISTS`) and must not lock large tables
  (`CREATE INDEX CONCURRENTLY` in its own migration).
- `audit_log` is append-only: never add UPDATE/DELETE paths or grants for application roles.
- LangGraph checkpointer and Postgres Store tables are created by their own `.setup()`; do not
  hand-write migrations for them.
- No cardholder data columns. Ever.
