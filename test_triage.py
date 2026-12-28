"""Offline tests for the agent loop. No API key needed and no API calls are made.

Run:  python -m unittest test_triage.py
"""
import json
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace as Obj

import triage

TICKETS = [
    {"id": 1, "type": "bug", "subject": "Save button broken", "description": "Saving makes duplicates."},
    {"id": 2, "type": "bug", "subject": "Insert page", "description": "The insert page does nothing."},
]
GOOD = {"type": "bug", "duplicate": "none", "priority": "normal", "primary_owner": "Dayshawn",
        "secondary_owner": "none", "owner_clue": "page", "reasoning": "x", "questions": [], "user_story": ""}


class Block(Obj):
    def model_dump(self):
        return dict(vars(self))


def text(answer):
    return Block(type="text", text=json.dumps(answer))


def tool_call(query, call_id="t1"):
    return Block(type="tool_use", id=call_id, name="search_tickets", input={"query": query})


class FakeClaude:
    """Plays back scripted replies and, like the real API, rejects empty messages."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []
        self.messages = self

    def create(self, **kwargs):
        for i, m in enumerate(kwargs["messages"]):
            if not m["content"]:
                raise AssertionError(f"messages.{i}: {m['role']} message has empty content")
            if m["role"] == "user" and isinstance(m["content"], list):
                for part in m["content"]:
                    if part.get("type") == "tool_result" and not part["content"]:
                        raise AssertionError("empty tool_result content")
        self.sent.append(json.loads(json.dumps(kwargs["messages"], default=str)))
        stop, content = self.replies.pop(0)
        return Obj(stop_reason=stop, content=content)


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        # Write logs to a temp folder instead of your real logs/ folder.
        self.tmp = tempfile.mkdtemp()
        self.log = triage.AuditLog()
        self.log.path = os.path.join(self.tmp, "test.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_agent(self, replies, ticket=TICKETS[1]):
        triage.client = FakeClaude(replies)
        return triage.triage("rules", ticket, TICKETS, self.log)

    def test_search_with_no_matches_sends_a_message_not_empty(self):
        result = self.run_agent([("tool_use", [tool_call("zebra")]), ("end_turn", [text(GOOD)])])
        self.assertEqual(result["type"], "bug")
        tool_result = triage.client.sent[1][2]["content"][0]["content"]
        self.assertEqual(tool_result, "No matching tickets found.")

    def test_empty_reply_is_retried_not_sent_back(self):
        # This is what crashed ticket 5: stop_reason "tool_use" with no content.
        result = self.run_agent([
            ("tool_use", [tool_call("insert page")]),
            ("tool_use", []),
            ("end_turn", [text(GOOD)]),
        ])
        self.assertEqual(result["primary_owner"], "Dayshawn")

    def test_search_finds_other_tickets_only(self):
        found = triage.search_tickets("save duplicates insert", TICKETS, current_id=2)
        self.assertEqual([t["id"] for t in found], [1])

    def test_search_ignores_common_words(self):
        # "page", "not" and "working" match almost everything, so they don't count.
        self.assertEqual(triage.search_tickets("page not working", TICKETS, current_id=1), [])

    def test_search_ranks_by_matches_and_returns_at_most_3(self):
        many = TICKETS + [
            {"id": n, "type": "bug", "subject": f"Ticket {n}", "description": "license report"}
            for n in range(3, 8)
        ] + [{"id": 9, "type": "bug", "subject": "License totals", "description": "License report totals wrong"}]
        found = triage.search_tickets("license report totals", many, current_id=1)
        self.assertEqual(len(found), 3)
        self.assertEqual(found[0]["id"], 9)  # matches 3 words, the others match 2
        self.assertEqual(found[0]["matched_words"], 3)

    def test_bad_value_gets_a_retry(self):
        result = self.run_agent([("end_turn", [text({**GOOD, "priority": "urgent"})]),
                                 ("end_turn", [text(GOOD)])])
        self.assertEqual(result["priority"], "normal")
        self.assertIn("priority must be one of", triage.client.sent[1][-1]["content"])

    def test_stops_after_max_steps(self):
        result = self.run_agent([("end_turn", [Block(type="text", text="not json")])] * triage.MAX_STEPS)
        self.assertTrue(result.get("needs_human"))

    def test_a_person_can_confirm_a_ticket_the_agent_gave_up_on(self):
        result = self.run_agent([("end_turn", [Block(type="text", text="not json")])] * 2)
        self.assertTrue(result["needs_human"])
        self.assertNotEqual(triage.check_answer(result), [])  # not without choosing real values
        fixes = {"type": "bug", "priority": "normal", "primary_owner": "Maya"}
        self.assertEqual(triage.check_answer({**result, **fixes}), [])

    def test_questions_must_be_a_list(self):
        # Text here once would have blanked the whole review page.
        result = self.run_agent([("end_turn", [text({**GOOD, "questions": "Which page?"})]),
                                 ("end_turn", [text(GOOD)])])
        self.assertEqual(result["questions"], [])
        self.assertIn("questions must be a list", triage.client.sent[1][-1]["content"])

    def test_answers_are_saved_with_the_standard_spelling(self):
        result = self.run_agent([("end_turn", [text({**GOOD, "type": "Bug", "priority": "Emergency",
                                                    "primary_owner": "maya"})])])
        self.assertEqual((result["type"], result["priority"], result["primary_owner"]),
                         ("bug", "emergency", "Maya"))

    def test_every_step_is_logged(self):
        self.run_agent([("tool_use", [tool_call("insert")]), ("end_turn", [text(GOOD)])])
        with open(self.log.path, encoding="utf-8") as f:
            events = [json.loads(line)["event"] for line in f]
        self.assertEqual(events, ["prompt", "response", "tool_call", "tool_result", "response", "final"])


if __name__ == "__main__":
    unittest.main()
