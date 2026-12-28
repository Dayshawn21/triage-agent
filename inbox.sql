CREATE TABLE IF NOT EXISTS inbox (
    id          INT GENERATED ALWAYS AS IDENTITY (START WITH 28) PRIMARY KEY,
    submit_id   TEXT NOT NULL UNIQUE,
    type        TEXT NOT NULL,
    subject     TEXT NOT NULL,
    description TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);