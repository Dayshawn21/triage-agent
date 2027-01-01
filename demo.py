"""The public demo: sample tickets, and a clean start each day.

Run:  python demo.py
      python demo.py --triage     (then run the agent too; the hosted cron job uses this)

The first run of each day clears what visitors did and puts the samples back.
Later runs that day change nothing. The first run ever also creates the tables.

WARNING: this deletes tickets. Only point DATABASE_URL at the demo database.
"""
import os
import subprocess
import sys
from datetime import date

import psycopg
from psycopg.types.json import Jsonb

from memory import fingerprint
from triage import load


def demo_limit():
    """How many tickets visitors can send in 24 hours. 0 means this isn't the demo.

    Settings are text, and the text "0" counts as true, so turn it into a number first.
    """
    return max(0, int(os.environ.get("DEMO_DAILY_LIMIT") or 0))


def create_tables(conn):
    """Create any tables that are missing. Safe to run again."""
    if conn.execute("SELECT 1 WHERE to_regclass('tickets') IS NULL").fetchone():
        conn.execute(load("schema.sql"))
    conn.execute(load("inbox.sql"))


def restore_samples(conn, day):
    """Put every sample ticket back, not confirmed. Leaves visitors' tickets alone.

    A visitor can send the same text as a sample. The two share one row, so keep
    the visitor's ticket ID, after the sample's own IDs.
    """
    for t in load("demo_tickets.json"):
        conn.execute(
            """INSERT INTO tickets AS t (fingerprint, ticket_ids, subject, description,
                   first_seen, last_seen, result)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (fingerprint) DO UPDATE SET
                 ticket_ids = EXCLUDED.ticket_ids || ARRAY(
                   SELECT id FROM unnest(t.ticket_ids) WITH ORDINALITY AS old (id, place)
                   WHERE id <> ALL (EXCLUDED.ticket_ids) ORDER BY place),
                 result = EXCLUDED.result,
                 confirmed = false, confirmed_on = NULL, confirmed_at = NULL,
                 agent_result = NULL, issue_url = NULL""",
            (fingerprint(t), t["ticket_ids"], t["subject"], t["description"],
             day, day, Jsonb(t["result"])))


def daily_reset(conn, day):
    """Clear the demo once a day. Returns False if today's reset already happened."""
    conn.execute("CREATE TABLE IF NOT EXISTS demo_resets (day date PRIMARY KEY)")
    first_today = conn.execute(
        "INSERT INTO demo_resets VALUES (%s) ON CONFLICT DO NOTHING RETURNING day",
        (day,)).fetchone()
    if first_today is None:
        return False
    conn.execute("DELETE FROM ticket_days")
    conn.execute("DELETE FROM tickets")
    # Keep the last 24 hours, even tickets that are done. The API counts them for the
    # daily limit, and the agent still has to answer the open ones.
    conn.execute("DELETE FROM inbox WHERE created_at < now() - interval '24 hours'")
    restore_samples(conn, day)
    return True


if __name__ == "__main__":
    url = os.environ.get("DATABASE_URL")
    if not url or not demo_limit():
        # Two settings, so this can't wipe a real database by accident.
        sys.exit("Set DATABASE_URL, and DEMO_DAILY_LIMIT above 0, first. This is only for the demo database.")
    # One transaction: if any step fails, nothing changes.
    with psycopg.connect(url) as conn:
        create_tables(conn)
        did_reset = daily_reset(conn, date.today())
    print("Demo reset: samples are back." if did_reset else "Demo already reset today.",
          flush=True)
    if "--triage" in sys.argv:
        # One command for both steps, because Render doesn't handle quotes in its
        # start command. Pass on the exit code, so a failed run shows as failed.
        sys.exit(subprocess.run([sys.executable, "triage.py", "--daily", "postgres"]).returncode)
