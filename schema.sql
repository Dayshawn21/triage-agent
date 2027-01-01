CREATE TABLE tickets (
  fingerprint  text PRIMARY KEY,
  ticket_ids   integer[] NOT NULL,
  subject      text NOT NULL,
  description  text NOT NULL,
  first_seen   date NOT NULL,
  last_seen    date NOT NULL,
  result       jsonb,
  confirmed    boolean NOT NULL DEFAULT false,
  confirmed_on date,
  app          text NOT NULL DEFAULT 'demo',
  agent_result jsonb,
  issue_url    text,
  confirmed_at timestamptz
);


CREATE TABLE ticket_days (
  day         date NOT NULL,
  fingerprint text NOT NULL REFERENCES tickets,
  PRIMARY KEY (day, fingerprint)
);