"""Day 10: break the agent on purpose.

Runs the REAL agent code (triage.py, memory.py) against a fake Claude that
misbehaves on cue. Offline: no API key, no cost, and your real memory.json is
never touched (each scenario uses a throwaway memory file).

Run:  python break_it.py 1      (scenarios 1 to 5)
      python break_it.py all

Write your prediction BEFORE you run a scenario. This script only shows what
happened. Working out why is your job.
"""
import json
import os
import re
import sys
import tempfile
import traceback
from types import SimpleNamespace as Obj

import anthropic

import triage
from memory import Memory

PROMPT = triage.load("prompt.txt")


# ------------------------------------------------------------ the fake Claude
class Block(Obj):
    def model_dump(self):
        return dict(vars(self))


def answer(duplicate="none"):
    return {"type": "bug", "duplicate": duplicate, "priority": "normal",
            "primary_owner": "Dayshawn", "secondary_owner": "none",
            "owner_clue": "page behavior", "reasoning": "Fake answer.",
            "questions": [], "user_story": ""}


def well_behaved(tid, call_no, messages):
    """A normal Claude: search once, then answer. Names a duplicate if the search found one."""
    subject = re.search(r"Subject: (.*)", messages[0]["content"]).group(1)
    if call_no == 1:
        return "tool_use", [Block(type="tool_use", id=f"t{tid}", name="search_tickets",
                                  input={"query": subject})]
    dup = "none"  # a duplicate only when the search found a ticket with the same subject
    for part in messages[-1]["content"]:
        if isinstance(part, dict) and part.get("type") == "tool_result" and part["content"].startswith("["):
            same = [h["id"] for h in json.loads(part["content"]) if h["subject"] == subject]
            dup = str(same[0]) if same else "none"
    return "end_turn", [Block(type="text", text=json.dumps(answer(dup)))]


class FakeClaude:
    def __init__(self, behave):
        self.behave = behave  # behave(ticket_id, call_no, messages) -> (stop_reason, content)
        self.calls = {}
        self.messages = self

    def create(self, **kwargs):
        tid = int(re.match(r"ID: (\d+)", kwargs["messages"][0]["content"]).group(1))
        self.calls[tid] = self.calls.get(tid, 0) + 1
        call_no = 1 + sum(m["role"] == "assistant" for m in kwargs["messages"])  # in this conversation
        stop, content = self.behave(tid, call_no, kwargs["messages"])
        return Obj(stop_reason=stop, content=content)


def timeout_error():
    return anthropic.APITimeoutError(request=None)


def connection_error():
    return anthropic.APIConnectionError(request=None)


# ------------------------------------------------------------------- helpers
def ticket(tid, subject, description):
    return {"id": tid, "type": "bug", "subject": subject, "description": description}


EXPORT = ("Export button does nothing", "When I click export on the license report nothing downloads.")
NAMES = ("Organization name cut off", "Long organization names are cut off in the table.")
COUNT = ("Wrong license count on dashboard", "The dashboard says 40 licenses but the license page shows 37.")
LOGIN = ("Can't log in after password reset", "After I reset my password the login page says it's invalid.")


def run_eval(tickets):
    """Same as `python triage.py` (one run, full output), on these tickets."""
    key = {str(t["id"]): {"type": "bug", "priority": "normal", "primary_owner": "Dayshawn",
                          "duplicate": "n/a"} for t in tickets}
    results = triage.run_once(PROMPT, tickets, key, verbose=True, all_tickets=tickets)
    oks = [ok for r in results.values() for _, ok in r.values() if ok is not None]
    print("=" * 60)
    print(f"Score: {sum(oks)}/{len(oks)}")


def run_daily(inbox, memory_path, day):
    """Same as `python triage.py --daily ...`, with a throwaway memory file."""
    triage.run_daily(inbox, Memory(memory_path), day)


crashes = []


def attempt(label, fn):
    """Run fn and report a crash instead of stopping the drill."""
    print(f"\n>>> {label}")
    try:
        fn()
        print(">>> finished without crashing")
    except BaseException as error:  # also catches Ctrl+C style interrupts
        frames = traceback.extract_tb(error.__traceback__)
        agent = [f for f in frames if os.path.basename(f.filename) in ("triage.py", "memory.py")]
        frame = (agent or frames)[-1]
        crashes.append(label)
        print(f">>> CRASHED: {type(error).__name__}: {error}")
        print(f">>> last agent line: {os.path.basename(frame.filename)} line {frame.lineno}: {frame.line}")


def show_calls(fake):
    total = sum(fake.calls.values())
    per = ", ".join(f"ticket {t}: {n}" for t, n in sorted(fake.calls.items())) or "none"
    print(f"\nCalls to Claude: {total} ({per})")


def show_memory(path):
    if not os.path.exists(path):
        print("Memory file: does not exist")
        return
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    print(f"Memory file: {len(data['tickets'])} remembered ticket(s)")
    for e in data["tickets"].values():
        print(f"  ids {e['ticket_ids']}: {e['subject']!r}, duplicate={e['result'].get('duplicate')!r}")
    for day, fps in data["days"].items():
        print(f"  day {day}: counted {len(fps)} ticket(s)")


def fresh_memory():
    return os.path.join(tempfile.mkdtemp(), "memory.json")


# ----------------------------------------------------------------- scenarios
def scenario_1():
    """Missing data. The web form sent ticket 42 with a subject but no description field."""
    tickets = [ticket(41, *EXPORT), {"id": 42, "type": "bug", "subject": NAMES[0]}, ticket(43, *COUNT), {"id": 44, "type": "bug", "subject": "Help"}]
    triage.client = fake = FakeClaude(well_behaved)
    attempt("Eval run on tickets 41, 42, 43", lambda: run_eval(tickets))
    show_calls(fake)


def scenario_2():
    """Malformed replies. After searching, Claude answers badly:
    ticket 51: prose around the JSON on its first answer, then clean JSON
    ticket 52: JSON cut off halfway (ran out of tokens), every time
    ticket 53: the word null"""
    def behave(tid, n, messages):
        if n == 1:
            return well_behaved(tid, n, messages)
        if tid == 51 and n == 2:
            return "end_turn", [Block(type="text", text="Here's my triage:\n" + json.dumps(answer()))]
        if tid == 52:
            return "max_tokens", [Block(type="text", text=json.dumps(answer())[:60])]
        if tid == 53:
            return "end_turn", [Block(type="text", text="null")]
        return "end_turn", [Block(type="text", text=json.dumps(answer()))]

    tickets = [ticket(51, *EXPORT), ticket(52, *NAMES), ticket(53, *COUNT)]
    triage.client = fake = FakeClaude(behave)
    attempt("Eval run on tickets 51, 52, 53", lambda: run_eval(tickets))
    show_calls(fake)


def scenario_3():
    """Timeout. The API takes too long on ticket 62's first call and times out."""
    def behave(tid, n, messages):
        if tid == 62 and n == 1:
            raise timeout_error()
        return well_behaved(tid, n, messages)

    tickets = [ticket(61, *EXPORT), ticket(62, *NAMES), ticket(63, *COUNT)]
    triage.client = fake = FakeClaude(behave)
    attempt("Eval run on tickets 61, 62, 63", lambda: run_eval(tickets))
    show_calls(fake)


def scenario_4():
    """Duplicate tickets in one day's inbox (daily mode, empty memory):
    71  export bug
    72  the same export bug, submitted again by the same customer (new ID)
    71  ticket 71 again, same ID (the form double-sent it)
    73  a different bug"""
    inbox = [ticket(71, *EXPORT), ticket(72, *EXPORT), ticket(71, *EXPORT), ticket(73, *LOGIN)]
    path = fresh_memory()
    triage.client = fake = FakeClaude(well_behaved)
    attempt("Daily run, 2026-12-20", lambda: run_daily(inbox, path, "2026-12-20"))
    show_calls(fake)
    show_memory(path)


def scenario_5():
    """Partial completion (daily mode, empty memory). Four tickets: 81, 82, 83, 84.
    The wifi drops on ticket 83's first call. Then the wifi comes back and you
    rerun the exact same command."""
    inbox = [ticket(81, *EXPORT), ticket(82, *NAMES), ticket(83, *COUNT), ticket(84, *LOGIN)]
    path = fresh_memory()

    def behave(tid, n, messages):
        if tid == 83 and n == 1:
            raise connection_error()
        return well_behaved(tid, n, messages)

    triage.client = fake = FakeClaude(behave)
    attempt("Daily run, 2026-12-20 (wifi drops)", lambda: run_daily(inbox, path, "2026-12-20"))
    show_calls(fake)
    show_memory(path)

    triage.client = fake = FakeClaude(well_behaved)
    attempt("Same daily run again (wifi is back)", lambda: run_daily(inbox, path, "2026-12-20"))
    show_calls(fake)
    show_memory(path)


def scenario_6():
    """Claude is down (daily mode, empty memory). Five tickets: 91 to 95.
    Every call fails. The run should stop after 3 failures in a row and
    list all five as NOT TRIAGED, including 94 and 95, which were never tried."""
    inbox = [ticket(91, *EXPORT), ticket(92, *NAMES), ticket(93, *COUNT), ticket(94, *LOGIN),
             ticket(95, "Search ignores filters", "Filtering by date still shows every license.")]
    path = fresh_memory()

    def behave(tid, n, messages):
        raise connection_error()  # the wifi drop from scenario 5, on every call

    triage.client = fake = FakeClaude(behave)
    attempt("Daily run, 2026-12-21 (Claude is down)", lambda: run_daily(inbox, path, "2026-12-21"))
    show_calls(fake)
    show_memory(path)


SCENARIOS = {"1": scenario_1, "2": scenario_2, "3": scenario_3, "4": scenario_4, "5": scenario_5,
             "6": scenario_6}

if __name__ == "__main__":
    picks = sys.argv[1:] or ["all"]
    if picks == ["all"]:
        picks = list(SCENARIOS)
    for pick in picks:
        if pick not in SCENARIOS:
            sys.exit(f"Pick a scenario 1 to {len(SCENARIOS)} (or all), not {pick!r}.")
        fn = SCENARIOS[pick]
        print("\n" + "#" * 60)
        print(f"# Scenario {pick}: {fn.__doc__.strip()}")
        print("#" * 60)
        fn()
    if crashes:  # so an automatic check shows as failed
        sys.exit(f"\nCrashed: {'; '.join(crashes)}")
