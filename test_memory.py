"""Offline tests for memory. No API key needed and no API calls are made.

Run:  python -m unittest test_memory.py
"""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import triage
from memory import Memory, fingerprint
from test_triage import BOARD_GOOD, GOOD, FakeClaude, text, tool_call

T21 = {"id": 21, "type": "bug", "subject": "Export button does nothing", "description": "Nothing downloads."}
T24 = {**T21, "id": 24}  # the same ticket coming in again under a new ID
BOARD = {**T21, "id": 25, "app": "front-desk-board"}  # the same words about another app
T30 = {"id": 30, "type": "bug", "subject": "Something else", "description": "Different problem."}


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "memory.json")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_same_ticket_same_fingerprint(self):
        messy = {**T21, "subject": "EXPORT button does nothing!!"}
        self.assertEqual(fingerprint(T21), fingerprint(messy))
        self.assertNotEqual(fingerprint(T21), fingerprint(T30))

    def test_same_words_about_another_app_is_another_ticket(self):
        self.assertNotEqual(fingerprint(T21), fingerprint(BOARD))
        # Saved before tickets recorded their app: these must keep matching.
        self.assertEqual(fingerprint(T21), "5160583327")
        self.assertEqual(fingerprint({**T21, "app": "demo"}), "5160583327")

    def test_other_alphabets_get_their_own_fingerprint(self):
        texts = ["保存できない", "Не работает", "🔥", "😀"]
        prints = {fingerprint({"subject": t, "description": ""}) for t in texts}
        self.assertEqual(len(prints), len(texts))

    def test_memory_survives_save_and_load(self):
        m = Memory(self.path)
        m.remember(T21, GOOD, "2026-12-16")
        m.save()
        again = Memory(self.path)
        self.assertEqual(again.lookup(T24)["ticket_ids"], [21])

    def test_counts_compare_with_previous_day(self):
        m = Memory(self.path)
        m.remember(T21, GOOD, "2026-12-16")
        m.remember(T24, GOOD, "2026-12-17")
        m.remember(T30, GOOD, "2026-12-17")
        m.remember(T30, GOOD, "2026-12-17")  # a rerun must not double count
        self.assertEqual(m.counts("2026-12-17"), (2, "2026-12-16", 1))
        self.assertEqual(m.counts("2026-12-16"), (1, None, None))

    def test_confirmed_answer_is_never_overwritten(self):
        m = Memory(self.path)
        m.remember(T21, GOOD, "2026-12-16")
        m.confirm(21, {"primary_owner": "Maya"}, "2026-12-16")
        m.remember(T24, {**GOOD, "primary_owner": "Dayshawn"}, "2026-12-17")
        self.assertEqual(m.lookup(T21)["result"]["primary_owner"], "Maya")
        self.assertEqual(m.lookup(T21)["ticket_ids"], [21, 24])

    def run_daily(self, memory, inbox, replies):
        triage.client = FakeClaude(replies)  # raises if called more times than replies given
        log = triage.AuditLog()
        log.path = os.path.join(self.tmp, "log.jsonl")  # keep test logs out of your logs/ folder
        with mock.patch.object(triage, "AuditLog", return_value=log), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            triage.run_daily(inbox, memory, "2026-12-17")
        return out.getvalue()

    def test_confirmed_ticket_is_reused_without_calling_claude(self):
        m = Memory(self.path)
        m.remember(T21, GOOD, "2026-12-16")
        m.confirm(21, {}, "2026-12-16")
        out = self.run_daily(m, [T24], replies=[])  # no replies: any API call would fail
        self.assertIn("reusing it (no API call)", out)

    def test_unconfirmed_ticket_is_triaged_fresh(self):
        # The risk: yesterday's answer might be wrong. Unconfirmed = don't trust it.
        m = Memory(self.path)
        m.remember(T21, {**GOOD, "priority": "emergency"}, "2026-12-16")
        out = self.run_daily(m, [T24], replies=[("end_turn", [text(GOOD)])])
        self.assertIn("never confirmed, so triaging it fresh", out)
        self.assertIn("answer changed since last time on: priority", out)
        self.assertEqual(m.lookup(T24)["result"]["priority"], "normal")

    def test_repeat_on_a_later_day_does_not_find_itself(self):
        m = Memory(self.path)
        m.remember(T21, GOOD, "2026-12-16")
        self.run_daily(m, [T24], replies=[("tool_use", [tool_call("export button")]),
                                          ("end_turn", [text(GOOD)])])
        found = triage.client.sent[1][2]["content"][0]["content"]
        self.assertEqual(found, "No matching tickets found.")

    def test_duplicate_search_stays_inside_one_app(self):
        board_too = {**BOARD, "id": 26, "description": "The export button is grey."}
        m = Memory(self.path)
        m.remember(T21, GOOD, "2026-12-16")
        m.remember(board_too, BOARD_GOOD, "2026-12-16")
        self.run_daily(m, [BOARD], replies=[("tool_use", [tool_call("export button")]),
                                            ("end_turn", [text(BOARD_GOOD)])])
        found = json.loads(triage.client.sent[1][2]["content"][0]["content"])
        self.assertEqual([t["id"] for t in found], [26])

    def test_each_ticket_gets_its_own_apps_rules(self):
        with mock.patch.object(triage, "triage", return_value=GOOD) as agent:
            self.run_daily(Memory(self.path), [T21, BOARD], replies=[])
        self.assertEqual([call.args[0] for call in agent.call_args_list],
                         [triage.load("prompt.txt"), triage.load("prompt_front_desk_board.txt")])

    def test_confirm_uses_the_database_url_from_the_env_file(self):
        def fake_load_dotenv():
            os.environ["DATABASE_URL"] = "from-env-file"

        with mock.patch.dict(os.environ), mock.patch("sys.argv", ["triage.py", "--confirm", "21"]), \
                mock.patch.object(triage, "load_dotenv", fake_load_dotenv), \
                mock.patch.object(triage, "PgMemory") as pg, mock.patch.object(triage, "confirm"):
            os.environ.pop("DATABASE_URL", None)
            triage.main()
        pg.assert_called_once_with("from-env-file")

    def test_confirm_rejects_bad_fix(self):
        m = Memory(self.path)
        m.remember(T21, GOOD, "2026-12-16")
        with self.assertRaises(SystemExit):
            triage.confirm(m, 21, ["primary_owner=Bob"], "2026-12-16")
        self.assertFalse(m.lookup(T21)["confirmed"])


if __name__ == "__main__":
    unittest.main()
