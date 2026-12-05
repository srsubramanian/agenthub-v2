-- 0005_hub_events: the event layer (docs/event-layer.md).
--
-- hub_events: every normalised event the API accepted, once per idempotency key (source:raw_id).
-- Locally it is also the queue the worker pulls from (delivered_at); in production the API
-- publishes to EventBridge and sets delivered_at when PutEvents succeeds. Rows are never deleted
-- by the application.
-- agent_wakes: written by the agent worker. One row per (event, agent): a replayed or redelivered
-- event finds its row and wakes nobody twice.

CREATE TABLE IF NOT EXISTS hub_events (
    key           TEXT PRIMARY KEY,
    type          TEXT NOT NULL,
    source        TEXT NOT NULL,
    team          TEXT NOT NULL,
    ref           TEXT NOT NULL,
    occurred_at   TIMESTAMPTZ NOT NULL,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at  TIMESTAMPTZ,
    seq           BIGSERIAL,
    doc           JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS hub_events_team ON hub_events (team, received_at);
CREATE INDEX IF NOT EXISTS hub_events_undelivered ON hub_events (seq) WHERE delivered_at IS NULL;

CREATE TABLE IF NOT EXISTS agent_wakes (
    event_key   TEXT NOT NULL,
    agent       TEXT NOT NULL,
    thread_id   TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed', 'skipped')),
    detail      TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (event_key, agent)
);
CREATE INDEX IF NOT EXISTS agent_wakes_thread ON agent_wakes (thread_id, updated_at);
