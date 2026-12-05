-- agent_outbox: written by the agent worker (teamhub_agents.effects). A run's card, review
-- request or withdrawal, and the hub events its rules emitted, kept until delivered, so a worker
-- that dies after a run loses none of it. Delivered in id order per thread.

CREATE TABLE IF NOT EXISTS agent_outbox (
    id            BIGSERIAL PRIMARY KEY,
    event_key     TEXT NOT NULL,
    agent         TEXT NOT NULL,
    seq           INT NOT NULL,
    team          TEXT NOT NULL,
    thread_id     TEXT NOT NULL,
    kind          TEXT NOT NULL
                  CHECK (kind IN ('card', 'review_request', 'review_withdraw', 'event')),
    payload       JSONB NOT NULL,
    recorded_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at  TIMESTAMPTZ,
    attempts      INT NOT NULL DEFAULT 0,
    last_error    TEXT,
    UNIQUE (event_key, agent, seq)
);
CREATE INDEX IF NOT EXISTS agent_outbox_pending
    ON agent_outbox (team, agent, thread_id, id) WHERE delivered_at IS NULL;
