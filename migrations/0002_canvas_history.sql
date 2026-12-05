-- 0002_canvas_history: full card documents, append-only card versions and canvas events,
-- canvas edits (chat and click-and-ask), notes and team settings.
--
-- History is append-only so a "go back in time" view can be rebuilt from card_versions and
-- canvas_events: nothing about a card is lost when it changes. `cards` holds only the latest
-- version of each card for fast reads; every write to it also inserts a card_versions row in the
-- same transaction.

ALTER TABLE cards ADD COLUMN IF NOT EXISTS doc JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE cards ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE cards ADD COLUMN IF NOT EXISTS hidden BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cards ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- Append-only. No UPDATE or DELETE grants for application roles.
CREATE TABLE IF NOT EXISTS card_versions (
    card_id     TEXT NOT NULL,
    version     INTEGER NOT NULL,
    team        TEXT NOT NULL,
    doc         JSONB NOT NULL,
    author      TEXT NOT NULL,
    change      TEXT NOT NULL,
    request     TEXT,
    edit_id     TEXT,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (card_id, version)
);
CREATE INDEX IF NOT EXISTS card_versions_team_at ON card_versions (team, at);

-- Append-only. Every LiveEvent a team sees, plus private edit status changes, with a timestamp.
CREATE TABLE IF NOT EXISTS canvas_events (
    id          BIGSERIAL PRIMARY KEY,
    team        TEXT NOT NULL,
    type        TEXT NOT NULL,
    actor       TEXT NOT NULL,
    subject_id  TEXT,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS canvas_events_team_at ON canvas_events (team, at);

-- One row per request to the canvas assistant. Status moves preview -> kept/shared/discarded/undone;
-- each move is also written to canvas_events, so the edit's history is never lost.
CREATE TABLE IF NOT EXISTS canvas_edits (
    id          TEXT PRIMARY KEY,
    team        TEXT NOT NULL,
    author      TEXT NOT NULL,
    status      TEXT NOT NULL,
    visibility  TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
    doc         JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS canvas_edits_team_author ON canvas_edits (team, author, status);

-- Notes go straight to the team canvas. Append-only.
CREATE TABLE IF NOT EXISTS card_notes (
    id          TEXT PRIMARY KEY,
    team        TEXT NOT NULL,
    card_id     TEXT NOT NULL,
    author      TEXT NOT NULL,
    text        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS card_notes_team_at ON card_notes (team, created_at DESC);

CREATE TABLE IF NOT EXISTS teams (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    on_call     JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS inbox_items_person ON inbox_items (person, status);
CREATE INDEX IF NOT EXISTS inbox_items_thread ON inbox_items (thread_id);
