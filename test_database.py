"""Tests for the Postgres parts: the API, the demo reset, and the agent's run lock.

They use a fake Claude, so they cost nothing. They need a Postgres server. They make
a new database on it and delete that database afterwards, so your tickets are safe.
Without TEST_DATABASE_URL, the tests that need Postgres are skipped.

Run:  $env:TEST_DATABASE_URL = "postgresql://postgres:localdev@127.0.0.1:6000/triage"
      python -m unittest test_database.py
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from unittest import mock

import psycopg
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from psycopg import conninfo, sql

import api
import demo
import triage
from pg_memory import PgMemory
from test_triage import BOARD_GOOD, GOOD, FakeClaude, text

SERVER = os.environ.get("TEST_DATABASE_URL")
TODAY = date.today().isoformat()
PASSWORD = "correct horse battery"
FIXES = {"type": "bug", "priority": "normal", "primary_owner": "Maya"}


class DemoLimitTests(unittest.TestCase):
    def test_only_a_number_above_0_turns_the_demo_on(self):
        for value, limit in [("", 0), ("0", 0), ("-5", 0), ("20", 20)]:
            with self.subTest(value), mock.patch.dict(os.environ, DEMO_DAILY_LIMIT=value):
                self.assertEqual(demo.demo_limit(), limit)


class SettingsTests(unittest.TestCase):
    def check(self, password, limit=0, hosted=True):
        with mock.patch.object(api, "REVIEW_PASSWORD", password), \
                mock.patch.object(api, "DEMO_DAILY_LIMIT", limit), \
                mock.patch.dict(os.environ, {"RENDER_EXTERNAL_HOSTNAME": "x.onrender.com"} if hosted else {}):
            if not hosted:
                os.environ.pop("RENDER_EXTERNAL_HOSTNAME", None)
            api.check_settings()

    def test_private_copy_needs_a_password_that_works_to_start(self):
        for password in ("", "short", "x" * 201):
            with self.subTest(password), self.assertRaisesRegex(RuntimeError, "REVIEW_PASSWORD"):
                self.check(password)
        self.check(PASSWORD)

    def test_demo_and_your_own_computer_need_no_password(self):
        self.check("", limit=20)
        self.check("", hosted=False)


@unittest.skipUnless(SERVER, "set TEST_DATABASE_URL to run the Postgres tests")
class DatabaseTests(unittest.TestCase):
    def setUp(self):
        name = f"triage_test_{uuid.uuid4().hex}"
        self.server("CREATE DATABASE {}", name)
        self.addCleanup(self.server, "DROP DATABASE {} WITH (FORCE)", name)
        self.url = conninfo.make_conninfo(SERVER, dbname=name)
        self.conn = psycopg.connect(self.url, autocommit=True)
        self.addCleanup(self.conn.close)
        demo.create_tables(self.conn)

        for setting, value in [("DATABASE_URL", self.url), ("DEMO_DAILY_LIMIT", 2),
                               ("REVIEW_PASSWORD", "")]:
            patch = mock.patch.object(api, setting, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.page = TestClient(api.app, base_url="http://localhost")

    def server(self, command, name):
        with psycopg.connect(SERVER, autocommit=True) as conn:
            conn.execute(sql.SQL(command).format(sql.Identifier(name)))

    def memory(self):
        memory = PgMemory(self.url)
        self.addCleanup(memory.conn.close)
        return memory

    def count(self, table):
        return self.conn.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0]

    def submit(self, submit_id, subject="Export is broken", description="Nothing downloads.", **more):
        return self.page.post("/inbox", json={"submit_id": submit_id, "type": "bug", "subject": subject,
                                              "description": description, **more})

    def test_api_sets_up_an_empty_database(self):
        self.conn.execute("DROP TABLE ticket_days, tickets, inbox, logins, wrong_logins")
        with self.page:  # starting the API creates the tables
            self.assertEqual(self.submit("first").status_code, 201)
            self.assertEqual(self.page.get("/tickets").json(), [])
        self.memory().remember({"id": 1, "subject": "One", "description": "x"}, GOOD, TODAY)
        with self.page:  # starting it again keeps them
            self.assertEqual(len(self.page.get("/tickets").json()), 1)

    # ------------------------------------------------------------ demo reset
    def test_limit_of_0_never_deletes_tickets(self):
        self.memory().remember({"id": 1, "subject": "Real", "description": "Keep me."}, GOOD, TODAY)
        run = subprocess.run([sys.executable, "demo.py"], capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.abspath(__file__)),
                             env={**os.environ, "DATABASE_URL": self.url, "DEMO_DAILY_LIMIT": "0"})
        self.assertEqual(run.returncode, 1)
        self.assertIn("DEMO_DAILY_LIMIT above 0", run.stderr)
        self.assertEqual(self.count("tickets"), 1)

    def test_reset_does_not_give_visitors_a_new_limit(self):
        self.assertEqual(self.submit("a").status_code, 201)
        self.assertEqual(self.submit("b").status_code, 201)
        self.conn.execute("UPDATE inbox SET status = 'done'")
        self.assertTrue(demo.daily_reset(self.conn, date.today()))
        self.assertEqual(self.submit("c").status_code, 429)

    def test_reset_clears_old_inbox_tickets(self):
        self.submit("old")
        self.conn.execute("UPDATE inbox SET created_at = now() - interval '25 hours'")
        self.submit("new")
        demo.daily_reset(self.conn, date.today())
        self.assertEqual(self.conn.execute("SELECT submit_id FROM inbox").fetchall(), [("new",)])

    def test_reset_happens_once_a_day(self):
        self.assertTrue(demo.daily_reset(self.conn, date.today()))
        self.assertFalse(demo.daily_reset(self.conn, date.today()))

    def test_restoring_samples_keeps_a_visitors_ticket_id(self):
        demo.restore_samples(self.conn, date.today())
        sample = triage.load("demo_tickets.json")[0]
        memory = self.memory()
        for new_id in (40, 28):
            memory.remember({**sample, "id": new_id}, GOOD, TODAY)
        for _ in range(2):  # a second restore must not add the IDs again
            self.assertEqual(self.page.post("/demo/samples").status_code, 204)
            self.assertEqual(memory.find_by_id(28)["ticket_ids"], sample["ticket_ids"] + [40, 28])

    def test_restoring_samples_forgets_what_visitors_confirmed(self):
        demo.restore_samples(self.conn, date.today())
        sample = triage.load("demo_tickets.json")[0]
        reply = self.page.post(f"/tickets/{sample['ticket_ids'][0]}/confirm",
                               json={"shown": sample["result"], "fixes": {}})
        self.assertEqual(reply.json()["agent_result"], sample["result"])
        self.page.post("/demo/samples")
        self.assertEqual(self.page.get("/tickets/confirmed").json(), [])
        self.assertEqual(self.conn.execute(
            "SELECT count(*) FROM tickets WHERE agent_result IS NOT NULL").fetchone()[0], 0)

    # ------------------------------------------------------------------ apps
    def test_same_words_about_two_apps_become_two_tickets(self):
        self.assertEqual(self.submit("a").status_code, 201)
        self.assertEqual(self.submit("b", app="front-desk-board").status_code, 201)
        self.run_agent(replies=[("end_turn", [text(GOOD)]), ("end_turn", [text(BOARD_GOOD)])])
        shown = self.page.get("/tickets").json()
        self.assertEqual([t["app"] for t in shown], ["demo", "front-desk-board"])
        self.assertEqual([len(t["ticket_ids"]) for t in shown], [1, 1])

    def test_unknown_app_is_refused(self):
        self.assertEqual(self.submit("a", app="someone-elses-app").status_code, 422)
        self.assertEqual(self.count("inbox"), 0)

    def test_retry_with_another_app_is_not_mistaken_for_the_first_try(self):
        self.submit("a")
        self.assertEqual(self.submit("a", app="front-desk-board").status_code, 409)

    def test_starting_the_api_updates_an_older_database(self):
        self.submit("old")
        self.memory().remember({"id": 1, "subject": "Old", "description": "x"}, GOOD, TODAY)
        for table, column in [("inbox", "app"), ("inbox", "visitor"), ("tickets", "app"),
                              ("tickets", "agent_result"), ("tickets", "issue_url"),
                              ("tickets", "confirmed_at")]:
            self.conn.execute(sql.SQL("ALTER TABLE {} DROP COLUMN {}").format(
                sql.Identifier(table), sql.Identifier(column)))
        for _ in range(2):  # starting it again must be safe
            with self.page:
                pass
        self.assertEqual(self.submit("new", app="front-desk-board").status_code, 201)
        self.assertEqual(self.conn.execute("SELECT app FROM inbox ORDER BY id").fetchall(),
                         [("demo",), ("front-desk-board",)])
        self.assertEqual(self.memory().find_by_id(1)["app"], "demo")
        self.assertEqual(self.page.post("/tickets/1/confirm", json={"shown": GOOD, "fixes": {}}).status_code, 200)

    # ----------------------------------------------------------------- login
    def need_password(self, password=PASSWORD):
        patch = mock.patch.object(api, "REVIEW_PASSWORD", password)
        patch.start()
        self.addCleanup(patch.stop)

    def log_in(self):
        token = self.page.post("/login", json={"password": PASSWORD}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    def test_only_sending_a_ticket_works_without_a_login(self):
        self.need_password()
        self.memory().remember({"id": 1, "subject": "Private", "description": "x"}, GOOD, TODAY)
        for headers in ({}, {"Authorization": "Bearer made-up"}, {"Authorization": "Bearer "}):
            for route in api.app.routes:
                if not isinstance(route, APIRoute) or route.path in ("/inbox", "/login"):
                    continue  # APIRoute leaves out FastAPI's own pages, which hold no tickets
                for method in route.methods:
                    with self.subTest(f"{method} {route.path}", headers=headers):
                        reply = self.page.request(method, route.path.replace("{ticket_id}", "1"),
                                                  headers=headers, json={"shown": GOOD, "fixes": {}})
                        self.assertEqual(reply.status_code, 401)
                        self.assertNotIn("Private", reply.text)
        self.assertFalse(self.memory().find_by_id(1)["confirmed"])
        self.assertEqual(self.submit("a").status_code, 201)

    def test_logging_in_and_out(self):
        self.need_password()
        self.memory().remember({"id": 1, "subject": "Private", "description": "x"}, GOOD, TODAY)
        self.assertEqual(self.page.post("/login", json={"password": "wrong"}).status_code, 403)
        self.assertEqual(self.count("logins"), 0)

        login, other_tab = self.log_in(), self.log_in()
        self.assertEqual(len(self.page.get("/tickets", headers=login).json()), 1)
        reply = self.page.post("/tickets/1/confirm", headers=login, json={"shown": GOOD, "fixes": {}})
        self.assertEqual(reply.status_code, 200)

        self.assertEqual(self.page.post("/logout", headers=login).status_code, 204)
        self.assertEqual(self.page.get("/tickets", headers=login).status_code, 401)
        self.assertEqual(self.page.get("/tickets", headers=other_tab).status_code, 200)

    def test_longest_password_allowed_can_log_in(self):
        longest = "x" * api.MAX_PASSWORD
        self.need_password(longest)
        api.check_settings()
        self.assertEqual(self.page.post("/login", json={"password": longest}).status_code, 200)

    def test_old_logins_stop_working(self):
        self.need_password()
        login = self.log_in()
        self.need_password("a brand new password")
        self.assertEqual(self.page.get("/tickets", headers=login).status_code, 401)
        self.need_password()
        self.assertEqual(self.page.get("/tickets", headers=login).status_code, 200)
        self.conn.execute("UPDATE logins SET expires_at = now() - interval '1 second'")
        self.assertEqual(self.page.get("/tickets", headers=login).status_code, 401)

    def test_database_never_holds_the_login_itself(self):
        self.need_password()
        token = self.log_in()["Authorization"].split()[1]
        self.assertNotIn(token, str(self.conn.execute("SELECT * FROM logins").fetchall()))

    # ---------------------------------------------------------------- limits
    def private_copy(self):
        """Like the private copy on Render: a password, no demo limit, and a proxy in front."""
        self.need_password()
        for patch in (mock.patch.object(api, "DEMO_DAILY_LIMIT", 0),
                      mock.patch.dict(os.environ, {"RENDER_EXTERNAL_HOSTNAME": "x.onrender.com"})):
            patch.start()
            self.addCleanup(patch.stop)

    def send(self, submit_id, visitor="203.0.113.1", **headers):
        return self.page.post("/inbox", headers={"CF-Connecting-IP": visitor, **headers}, json={
            "submit_id": submit_id, "type": "bug", "subject": "x", "description": "x",
            "app": "front-desk-board"}).status_code

    def guess(self, password, visitor="203.0.113.1", **headers):
        return self.page.post("/login", json={"password": password},
                              headers={"CF-Connecting-IP": visitor, **headers}).status_code

    def test_one_visitor_cannot_send_too_many_reports(self):
        self.private_copy()
        for n in range(api.VISITOR_REPORTS):
            self.assertEqual(self.send(f"a{n}"), 201)
        self.assertEqual(self.send("a0"), 201)  # retrying one that was saved is fine
        self.assertEqual(self.send("one more"), 429)
        self.assertEqual(self.send("faked", **{"X-Forwarded-For": "198.51.100.9"}), 429)
        self.assertEqual(self.send("someone else", visitor="203.0.113.2"), 201)
        self.assertEqual(self.send("reviewer", **self.log_in()), 201)

        self.conn.execute("UPDATE inbox SET created_at = now() - interval '25 hours'")
        self.assertEqual(self.send("next day"), 201)

    def test_everyone_together_cannot_send_too_many_reports(self):
        self.private_copy()
        with mock.patch.object(api, "DAILY_REPORTS", 2):
            self.assertEqual([self.send(f"r{n}", visitor=f"203.0.113.{n}") for n in range(3)], [201, 201, 429])

    def test_visitor_addresses_are_scrambled_and_then_cleared(self):
        self.private_copy()
        self.send("old")
        self.assertNotIn("203.0.113.1", str(self.conn.execute("SELECT * FROM inbox").fetchall()))
        self.conn.execute("UPDATE inbox SET created_at = now() - interval '25 hours'")
        self.send("new", visitor="203.0.113.2")
        self.assertEqual(self.conn.execute("SELECT submit_id FROM inbox WHERE visitor IS NULL").fetchall(),
                         [("old",)])

    def test_one_home_with_ipv6_counts_as_one_visitor(self):
        self.private_copy()
        for n in range(api.VISITOR_REPORTS):
            self.assertEqual(self.send(f"a{n}", visitor=f"2001:db8:1:1::{n + 1}"), 201)
        self.assertEqual(self.send("same home", visitor="2001:db8:1:1:ffff::9"), 429)
        self.assertEqual(self.send("another home", visitor="2001:db8:1:2::1"), 201)

    def test_spam_trap(self):
        self.private_copy()
        self.assertEqual(self.submit("bot", website="http://spam.example").status_code, 400)
        self.assertEqual(self.count("inbox"), 0)
        self.assertEqual(self.submit("person", website="").status_code, 201)

    def test_wrong_passwords_are_limited(self):
        self.private_copy()
        for _ in range(api.WRONG_LOGINS):
            self.assertEqual(self.guess("wrong"), 403)
        self.assertEqual(self.guess(PASSWORD), 429)  # a lucky guess must not work either
        self.assertEqual(self.guess(PASSWORD, **{"X-Forwarded-For": "198.51.100.9"}), 429)
        self.assertEqual(self.guess(PASSWORD, visitor="203.0.113.2"), 200)
        self.conn.execute("UPDATE wrong_logins SET tried_at = now() - interval '16 minutes'")
        self.assertEqual(self.guess(PASSWORD), 200)

    def test_you_can_log_in_while_the_agent_runs(self):
        self.private_copy()
        self.assertTrue(self.memory().start_run())
        self.conn.execute(sql.SQL("ALTER DATABASE {} SET lock_timeout = '2s'").format(
            sql.Identifier(self.conn.info.dbname)))  # fail, rather than wait forever
        self.assertEqual(self.guess(PASSWORD), 200)

    def test_guesses_sent_together_cannot_beat_the_limit(self):
        self.private_copy()
        with ThreadPoolExecutor(12) as pool:
            replies = list(pool.map(self.guess, ["wrong"] * 12))
        self.assertEqual(replies.count(403), api.WRONG_LOGINS)

    # ----------------------------------------------------------- review list
    def test_emergencies_come_first_then_the_oldest(self):
        emergency = {**GOOD, "priority": "emergency"}
        memory = self.memory()
        for ticket_id, result in [(4, emergency), (1, GOOD), (3, None), (2, emergency)]:
            memory.remember({"id": ticket_id, "subject": f"Ticket {ticket_id}", "description": "x"},
                            result, TODAY)
        # Like a row with no answer at all, not the JSON value null.
        self.conn.execute("UPDATE tickets SET result = NULL WHERE 3 = ANY(ticket_ids)")
        shown = [t["ticket_ids"][0] for t in self.page.get("/tickets").json()]
        self.assertEqual(shown, [2, 4, 1, 3])

    # ------------------------------------------------------------ confirming
    def test_confirmed_answer_no_longer_needs_a_human(self):
        gave_up = triage.needs_human("Claude gave 2 bad answers in a row")
        memory = self.memory()
        memory.remember({"id": 1, "subject": "One", "description": "x"}, gave_up, TODAY)
        memory.remember({"id": 2, "subject": "Two", "description": "x"}, gave_up, TODAY)

        reply = self.page.post("/tickets/1/confirm", json={"shown": gave_up, "fixes": FIXES})
        self.assertEqual(reply.status_code, 200)
        with contextlib.redirect_stdout(io.StringIO()):
            triage.confirm(memory, 2, [f"{k}={v}" for k, v in FIXES.items()], TODAY)

        for ticket_id in (1, 2):
            saved = memory.find_by_id(ticket_id)
            self.assertTrue(saved["confirmed"])
            self.assertFalse(saved["result"]["needs_human"])

    def test_front_desk_board_tickets_go_to_a_component(self):
        memory = self.memory()
        for ticket_id in (1, 2):
            memory.remember({"id": ticket_id, "app": "front-desk-board", "subject": f"Ticket {ticket_id}",
                             "description": "x"}, BOARD_GOOD, TODAY)

        def confirm(owner):
            return self.page.post("/tickets/1/confirm", json={
                "shown": BOARD_GOOD, "fixes": {"primary_owner": owner}}).status_code

        self.assertEqual(confirm("Maya"), 400)
        self.assertEqual(confirm("Billing"), 200)
        with contextlib.redirect_stdout(io.StringIO()):
            triage.confirm(memory, 2, ["primary_owner=Billing"], TODAY)
        for ticket_id in (1, 2):
            self.assertEqual(memory.find_by_id(ticket_id)["result"]["primary_owner"], "Billing")

    def test_confirming_keeps_the_agents_own_answer(self):
        memory = self.memory()
        for ticket_id in (1, 2):
            memory.remember({"id": ticket_id, "subject": f"Ticket {ticket_id}", "description": "x"}, GOOD, TODAY)
        fixed = "Dayshawn" if GOOD["primary_owner"] == "Maya" else "Maya"
        self.page.post("/tickets/1/confirm", json={"shown": GOOD, "fixes": {"primary_owner": fixed}})
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(2):  # confirming it again doesn't replace the agent's answer with yours
                triage.confirm(memory, 2, [f"primary_owner={fixed}"], TODAY)
        shown = self.page.get("/tickets/confirmed").json()
        self.assertEqual([t["ticket_ids"] for t in shown], [[2], [1]])
        for ticket in shown:
            self.assertEqual(ticket["agent_result"], GOOD)
            self.assertEqual(ticket["result"]["primary_owner"], fixed)

    def test_saving_a_github_issue(self):
        memory = self.memory()
        memory.remember({"id": 1, "app": "front-desk-board", "subject": "One", "description": "x"}, BOARD_GOOD, TODAY)
        memory.remember({"id": 2, "subject": "Two", "description": "x"}, GOOD, TODAY)

        def save(url, ticket_id=1, shown=None):
            return self.page.post(f"/tickets/{ticket_id}/issue", json={"url": url, "shown": shown})

        issue = "https://github.com/Dayshawn21/front-desk-board/issues/12"
        self.assertEqual(save(issue).status_code, 409)  # not confirmed yet
        memory.confirm(1, {}, TODAY)
        memory.confirm(2, {}, TODAY)
        self.assertEqual(save(f" {issue}#issuecomment-5 ").json(), {"issue_url": issue})
        for wrong in ("javascript:alert(1)", "https://github.com/someone/else/issues/12", issue + "x",
                      "https://github.com.evil.example/Dayshawn21/front-desk-board/issues/12",
                      "https://evil.example/" + issue,
                      "https://github.com/Dayshawn21/front-desk-board/pull/12"):
            with self.subTest(wrong):
                self.assertEqual(save(wrong, shown=issue).status_code, 400)
        self.assertEqual(save(issue, ticket_id=2).status_code, 400)  # a made-up ticket
        self.assertEqual(save(issue, ticket_id=99).status_code, 404)

        shown = {t["ticket_ids"][0]: t for t in self.page.get("/tickets/confirmed").json()}
        self.assertEqual((shown[1]["issue_url"], shown[1]["repo"]), (issue, "Dayshawn21/front-desk-board"))
        self.assertIsNone(shown[2]["repo"])
        self.assertEqual(save("", shown=issue).json(), {"issue_url": None})

    def test_reviewers_cannot_replace_each_others_issue(self):
        self.memory().remember({"id": 1, "app": "front-desk-board", "subject": "One", "description": "x"},
                               BOARD_GOOD, TODAY)
        self.memory().confirm(1, {}, TODAY)

        def save(number, shown=None):
            address = f"https://github.com/Dayshawn21/front-desk-board/issues/{number}" if number else ""
            return self.page.post("/tickets/1/issue", json={"url": address, "shown": shown}).status_code

        self.assertEqual(save(12), 200)
        self.assertEqual(save(13), 409)  # this page still shows no issue
        self.assertEqual(save(None), 409)
        self.assertEqual(save(12), 200)  # the same address again, such as a retry, is fine
        self.assertTrue(self.page.get("/tickets/confirmed").json()[0]["issue_url"].endswith("/12"))

    def test_last_ticket_confirmed_comes_first(self):
        memory = self.memory()
        for ticket_id in (20, 100, 5):
            memory.remember({"id": ticket_id, "subject": f"Ticket {ticket_id}", "description": "x"}, GOOD, TODAY)
        memory.confirm(5, {}, TODAY)
        self.conn.execute("UPDATE tickets SET confirmed_at = NULL")  # confirmed before times were kept
        for ticket_id in (100, 20):
            self.page.post(f"/tickets/{ticket_id}/confirm", json={"shown": GOOD, "fixes": {}})
        shown = [t["ticket_ids"][0] for t in self.page.get("/tickets/confirmed").json()]
        self.assertEqual(shown, [20, 100, 5])

    # ------------------------------------------------------------- agent runs
    def run_agent(self, replies):
        """Run `python triage.py --daily postgres` with a fake Claude."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        log = triage.AuditLog()
        log.path = os.path.join(tmp, "log.jsonl")  # keep test logs out of your logs/ folder
        settings = {"DATABASE_URL": self.url, "ANTHROPIC_API_KEY": "fake"}
        with mock.patch.dict(os.environ, settings), \
                mock.patch("sys.argv", ["triage.py", "--daily", "postgres"]), \
                mock.patch.object(triage.anthropic, "Anthropic", return_value=FakeClaude(replies)), \
                mock.patch.object(triage, "AuditLog", return_value=log), \
                mock.patch.object(triage, "open_memory", lambda path: self.memory()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            triage.main()
        return out.getvalue()

    def test_second_agent_run_stops_while_the_first_is_going(self):
        self.submit("a")
        first = self.memory()
        self.assertTrue(first.start_run())
        self.assertIn("Another agent run", self.run_agent(replies=[]))  # any call to Claude fails
        self.assertEqual(len(first.open_tickets()), 1)

        first.conn.close()  # frees the lock, as a crash would
        self.run_agent(replies=[("end_turn", [text(GOOD)])])
        self.assertEqual(self.memory().open_tickets(), [])
        self.assertEqual(self.count("tickets"), 1)


if __name__ == "__main__":
    unittest.main()
