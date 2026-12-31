"""One-time copy: data/memory.json -> the Postgres tickets table."""
import json
import os

import psycopg
from psycopg.types.json import Jsonb

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:localdev@127.0.0.1:6000/triage")

with open("data/memory.json", encoding="utf-8") as f:
    tickets = json.load(f)["tickets"]

with psycopg.connect(DATABASE_URL) as conn:
    for fingerprint, t in tickets.items():
        conn.execute(
            """INSERT INTO tickets (fingerprint, ticket_ids, subject, description,
                   first_seen, last_seen, result, confirmed, confirmed_on, app)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (fingerprint) DO NOTHING""",
            (fingerprint, t["ticket_ids"], t["subject"], t["description"],
             t["first_seen"], t["last_seen"], Jsonb(t["result"]),
             t["confirmed"], t["confirmed_on"], t.get("app", "demo")))
    count = conn.execute("SELECT count(*) FROM tickets").fetchone()[0]

print(f"Tickets in Postgres: {count}")