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

-- Reviewers who are logged in. Only a hash of each login is kept, so reading this table lets nobody in.
CREATE TABLE IF NOT EXISTS logins (
    token_hash  TEXT PRIMARY KEY,
    expires_at  TIMESTAMPTZ NOT NULL
);
