-- 0001_init: core tables. LangGraph checkpointer and Postgres Store create their own tables via .setup().
CREATE TABLE IF NOT EXISTS cards (
    id          TEXT PRIMARY KEY,
    team        TEXT NOT NULL,
    agent       TEXT NOT NULL,
    thread_id   TEXT NOT NULL,
    title       TEXT NOT NULL,
    why         TEXT NOT NULL,
    urgency     SMALLINT NOT NULL CHECK (urgency BETWEEN 0 AND 100),
    kind        TEXT NOT NULL,
    body        JSONB NOT NULL DEFAULT '{}'::jsonb,
    sources     JSONB NOT NULL DEFAULT '[]'::jsonb,
    pinned      BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS cards_team_urgency ON cards (team, urgency DESC);

CREATE TABLE IF NOT EXISTS inbox_items (
    id          TEXT PRIMARY KEY,
    person      TEXT NOT NULL,
    agent       TEXT NOT NULL,
    thread_id   TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('notify', 'question', 'review')),
    title       TEXT NOT NULL,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    approver    TEXT,
    status      TEXT NOT NULL DEFAULT 'open',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Append-only. No UPDATE or DELETE grants for application roles.
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor       TEXT NOT NULL,
    action      TEXT NOT NULL,
    thread_id   TEXT,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb
);
