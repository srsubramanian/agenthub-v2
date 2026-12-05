-- 0004_workstreams: owned slices of an area (e.g. vulnerability break-fixes inside Security).
--
-- One row per workstream holds its current owner for fast reads. Every change of owner (claim,
-- release, undo) is also written to canvas_events, so who owned what, when, is never lost.

CREATE TABLE IF NOT EXISTS workstreams (
    team        TEXT NOT NULL,
    id          TEXT NOT NULL,
    area        TEXT NOT NULL,
    position    INTEGER NOT NULL DEFAULT 0,
    owner       TEXT,
    doc         JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (team, id)
);
CREATE INDEX IF NOT EXISTS workstreams_owner ON workstreams (team, owner);
