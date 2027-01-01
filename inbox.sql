CREATE TABLE IF NOT EXISTS inbox (
    id          INT GENERATED ALWAYS AS IDENTITY (START WITH 28) PRIMARY KEY,
    submit_id   TEXT NOT NULL UNIQUE,
    type        TEXT NOT NULL,
    subject     TEXT NOT NULL,
    description TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    app         TEXT NOT NULL DEFAULT 'demo'
);

-- Databases made before tickets recorded their app. Safe to run again.
ALTER TABLE inbox ADD COLUMN IF NOT EXISTS app TEXT NOT NULL DEFAULT 'demo';
ALTER TABLE IF EXISTS tickets ADD COLUMN IF NOT EXISTS app TEXT NOT NULL DEFAULT 'demo';

-- What the agent answered before a person confirmed it, and the GitHub issue made from the ticket.
ALTER TABLE IF EXISTS tickets ADD COLUMN IF NOT EXISTS agent_result JSONB;
ALTER TABLE IF EXISTS tickets ADD COLUMN IF NOT EXISTS issue_url TEXT;
-- confirmed_on has no time, so it can't put one day's tickets in order.
ALTER TABLE IF EXISTS tickets ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMPTZ;

-- Who sent it, scrambled. Only for the limit on each visitor, and cleared after a day.
ALTER TABLE inbox ADD COLUMN IF NOT EXISTS visitor TEXT;

-- Reviewers who are logged in. Only a hash of each login is kept, so reading this table lets nobody in.
CREATE TABLE IF NOT EXISTS logins (
    token_hash  TEXT PRIMARY KEY,
    expires_at  TIMESTAMPTZ NOT NULL
);

-- Wrong passwords, to slow down guessing. Cleared after 15 minutes.
CREATE TABLE IF NOT EXISTS wrong_logins (
    visitor     TEXT NOT NULL,
    tried_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
