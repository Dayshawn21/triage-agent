"""Postgres version of Memory: same function names, one row per ticket."""
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from memory import app_of, fingerprint

COLUMNS = """ticket_ids, app, subject, description, first_seen::text, last_seen::text,
             result, confirmed, confirmed_on::text"""


class PgMemory:
    def __init__(self, url):
        self.conn = psycopg.connect(url, row_factory=dict_row, autocommit=True)

    def start_run(self):
        """Take the lock for one agent run. False if another run already has it.

        Two runs at once would both pay Claude to sort the same tickets. Postgres
        frees the lock when this connection closes, even after a crash.
        (Locks 1 and 3 are the API's, for the report and login limits.)
        """
        return self.conn.execute("SELECT pg_try_advisory_lock(2) AS ok").fetchone()["ok"]

    def _find(self, where, params=()):
        sql = f"SELECT {COLUMNS} FROM tickets WHERE {where} ORDER BY ticket_ids"
        return self.conn.execute(sql, params).fetchall()

    def lookup(self, ticket):
        rows = self._find("fingerprint = %s", (fingerprint(ticket),))
        return rows[0] if rows else None

    def find_by_id(self, ticket_id):
        rows = self._find("%s = ANY(ticket_ids)", (ticket_id,))
        return rows[0] if rows else None

    def unconfirmed(self):
        return self._find("confirmed = false")

    def as_tickets(self):
        return [{"id": e["ticket_ids"][0], "app": e["app"], "type": "", "subject": e["subject"],
                 "description": e["description"]} for e in self._find("true")]

    def remember(self, ticket, result, day):
        values = {"fp": fingerprint(ticket), "id": ticket["id"], "day": day,
                  "app": app_of(ticket),
                  "subject": ticket["subject"], "description": ticket["description"],
                  "result": Jsonb(result)}
        with self.conn.transaction():
            self.conn.execute(
                """INSERT INTO tickets AS t (fingerprint, ticket_ids, app, subject,
                       description, first_seen, last_seen, result)
                   VALUES (%(fp)s, ARRAY[%(id)s::int], %(app)s, %(subject)s,
                       %(description)s, %(day)s, %(day)s, %(result)s)
                   ON CONFLICT (fingerprint) DO UPDATE SET
                     ticket_ids = CASE WHEN %(id)s::int = ANY(t.ticket_ids)
                       THEN t.ticket_ids ELSE t.ticket_ids || %(id)s::int END,
                     last_seen = EXCLUDED.last_seen,
                     result = CASE
                       WHEN t.confirmed THEN t.result
                       WHEN t.last_seen = EXCLUDED.last_seen
                         AND t.ticket_ids[1] <> %(id)s::int THEN t.result
                       ELSE EXCLUDED.result END""", values)
            self.conn.execute(
                """INSERT INTO ticket_days (day, fingerprint) VALUES (%(day)s, %(fp)s)
                   ON CONFLICT DO NOTHING""", values)

    def confirm(self, ticket_id, fixes, day):
        self.conn.execute(
            """UPDATE tickets SET result = COALESCE(result, '{}') || %s,
                   -- Confirming it again must not replace the agent's own answer.
                   agent_result = CASE WHEN confirmed THEN agent_result ELSE result END,
                   confirmed = true, confirmed_on = %s, confirmed_at = now()
               WHERE %s = ANY(ticket_ids)""", (Jsonb(fixes), day, ticket_id))
        return self.find_by_id(ticket_id)

    def counts(self, day):
        rows = self.conn.execute(
            """SELECT day::text AS day, count(*) AS total FROM ticket_days
               WHERE day <= %s GROUP BY 1 ORDER BY 1 DESC LIMIT 2""", (day,)).fetchall()
        today = rows.pop(0)["total"] if rows and rows[0]["day"] == day else 0
        return (today, rows[0]["day"], rows[0]["total"]) if rows else (today, None, None)

    def save(self):
        pass

    def open_tickets(self):
        return self.conn.execute(
            """SELECT id, app, type, subject, description FROM inbox
               WHERE status = 'open' ORDER BY id""").fetchall()

    def mark_done(self, ticket_id):
        self.conn.execute(
            "UPDATE inbox SET status = 'done' WHERE id = %s", (ticket_id,))
