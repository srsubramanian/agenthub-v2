-- 0003_validation_runs: results of the prod validation suite (docs/prod-validation.md).
--
-- Append-only: a re-run is a new row. No UPDATE or DELETE grants for application roles.
-- `doc` holds the scrubbed result (counts, failed test titles, first error lines); no secrets,
-- screenshots or traces are stored here.

CREATE TABLE IF NOT EXISTS validation_runs (
    id           TEXT PRIMARY KEY,
    team         TEXT NOT NULL,
    suite        TEXT NOT NULL,
    thread_id    TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('passed', 'flaky', 'failed', 'not_run')),
    started_at   TIMESTAMPTZ NOT NULL,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    doc          JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS validation_runs_team_suite ON validation_runs (team, suite, received_at);
CREATE INDEX IF NOT EXISTS validation_runs_thread ON validation_runs (thread_id);
