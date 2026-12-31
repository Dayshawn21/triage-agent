"""Bug triage agent, v2.1: a tool-using agent loop.

For each ticket, Claude can call one read-only tool, search_tickets, to look for
duplicates. The script runs that tool, sends the result back, and repeats until
Claude gives its final JSON (at most MAX_STEPS times). Every step is written to
a log file under logs/ so you can see exactly what happened.

Run:  python triage.py
      python triage.py --runs 3 --predict 5,8,9,10   (consistency check)
      python triage.py --holdout --runs 3              (unseen tickets 11-15)
      python triage.py --app front-desk-board          (score Front Desk Board's tickets)
      python triage.py --daily inbox_day1.json         (a day's tickets, with memory)
      python triage.py --confirm 22                    (a human checked ticket 22)
"""
import argparse
import json
import os
import re
import sys
from datetime import date, datetime

import anthropic
from dotenv import load_dotenv

from memory import DEFAULT_APP, Memory, app_of, fingerprint
from pg_memory import PgMemory
MODEL = "claude-sonnet-5-5"
MAX_STEPS = 5  # guardrail: most calls to Claude allowed for one ticket

# Each app has its own rules, and its own choices for primary_owner. Dayshawn maintains
# Front Desk Board alone, so its tickets go to a part of the app, not to a person.
RULES = {DEFAULT_APP: "prompt.txt", "front-desk-board": "prompt_front_desk_board.txt"}
OWNERS = {
    DEFAULT_APP: {"Dayshawn", "Maya"},
    "front-desk-board": {"Schedule board", "Booking", "AI assist", "Billing", "Patient pages", "C# API"},
}

client = None  # created in main(), so the tests can swap in a fake Claude


def load(path):
    """Read a file next to this script (text or JSON)."""
    full = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    with open(full, encoding="utf-8") as f:
        return json.load(f) if path.endswith(".json") else f.read()


def parse_json(text):
    """Claude sometimes wraps JSON in ```json fences. Strip them, then parse."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    return json.loads(text)


# ---------------------------------------------------------------- audit trail
class AuditLog:
    """Writes one JSON line per step to logs/run-<time>.jsonl."""

    def __init__(self):
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.path = os.path.join(folder, f"run-{stamp}.jsonl")

    def write(self, ticket_id, step, event, data):
        line = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "ticket": ticket_id,
            "step": step,
            "event": event,  # prompt, response, tool_call, tool_result, error, final
            "data": data,
        }
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, default=str) + "\n")


# ----------------------------------------------------------------------- tool
# Read-only: it can only look at tickets. There are no tools that change anything.
TOOLS = [
    {
        "name": "search_tickets",
        "description": (
            "Search the other open tickets by keyword. Returns the id, subject and "
            "description of each ticket that matches. Use it to check for duplicates "
            "or related tickets. You can call it more than once with different words."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "a few keywords, e.g. 'save duplicate organization'"}
            },
            "required": ["query"],
        },
    }
]

TOOL_NOTE = """
Open tickets are not listed here. Before you answer, use the search_tickets tool
with a few keywords from the ticket to look for duplicates or related tickets.
When you are done, reply with the JSON only."""

# Common words that match almost every ticket, so they only add noise.
STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "are", "not", "but", "you", "was", "have",
    "from", "its", "it's", "when", "what", "into", "then", "there", "they", "all", "can",
    "should", "would", "doing", "going", "getting", "seeing", "see", "want", "need",
    "page", "pages", "working", "work", "works", "broken", "issue", "problem", "bug",
}
MAX_RESULTS = 3
MIN_SUBJECT_WORDS = 3  # one cutoff for every ticket: a subject-only ticket needs this many words


def words_in(text):
    """Lowercase words, without common words, with a plural 's' removed."""
    words = set()
    for w in re.findall(r"[a-z0-9']+", text.lower()):
        if len(w) > 2 and w not in STOP_WORDS:
            words.add(w[:-1] if w.endswith("s") and len(w) > 3 else w)
    return words


def search_tickets(query, all_tickets, current_id):
    """Return up to 3 other tickets that share the most whole words with the query."""
    query_words = words_in(query)
    scored = []
    for t in all_tickets:
        if t["id"] == current_id:
            continue
        shared = query_words & words_in(f"{t['subject']} {t['description']}")
        if shared:
            scored.append((len(shared), t, shared))
    scored.sort(key=lambda item: -item[0])  # most matching words first
    return [
        {"id": t["id"], "subject": t["subject"], "description": t["description"],
         "matched_words": len(shared), "of_query_words": len(query_words)}
        for _, t, shared in scored[:MAX_RESULTS]
    ]


# ------------------------------------------------------------------ guardrails
REQUIRED_KEYS = ["type", "duplicate", "priority", "primary_owner", "secondary_owner",
                 "owner_clue", "reasoning", "questions", "user_story"]
VALID = {
    "type": {"bug", "feature request", "working as intended", "needs human decision"},
    "priority": {"emergency", "normal"},
}


def valid_values(app):
    """The values allowed in each field, for tickets about this app."""
    return {**VALID, "primary_owner": OWNERS[app]}


def check_answer(answer, app=DEFAULT_APP):
    """Return a list of problems with Claude's final JSON (empty list = OK)."""
    # Valid JSON isn't always an object: `null`, `[]` or `"text"` parse fine
    # but have no keys, so `k not in answer` would crash on them.
    if not isinstance(answer, dict):
        return [f"reply must be a JSON object with keys, got {type(answer).__name__}"]
    problems = [f"missing key '{k}'" for k in REQUIRED_KEYS if k not in answer]
    for key, allowed in valid_values(app).items():
        value = str(answer.get(key, "")).strip().lower()
        if key in answer and value not in {a.lower() for a in allowed}:
            problems.append(f"{key} must be one of {sorted(allowed)}, got '{answer[key]}'")
    # The review page draws these two, so the wrong kind of value would break it.
    if "reasoning" in answer and not isinstance(answer["reasoning"], str):
        problems.append("reasoning must be text")
    questions = answer.get("questions", [])
    if not isinstance(questions, list) or not all(isinstance(q, str) for q in questions):
        problems.append("questions must be a list of text")
    return problems


def tidy_answer(answer, app=DEFAULT_APP):
    """Return a copy with the standard spelling, e.g. "Emergency" becomes "emergency".

    check_answer ignores capitals, but the review page compares exact values.
    Only call this on an answer that passed check_answer. Such an answer is
    complete, so it no longer needs a human (see needs_human below).
    """
    tidy = dict(answer)
    for key, allowed in valid_values(app).items():
        value = str(answer[key]).strip().lower()
        tidy[key] = next(a for a in allowed if a.lower() == value)
    if "needs_human" in tidy:
        # Not removed: confirm() adds this answer on top of the old one, so the old
        # True would stay.
        tidy["needs_human"] = False
    return tidy


def clean_ticket(ticket):
    """Return a copy where subject and description are always text."""
    clean = dict(ticket)
    for field in ("subject", "description"):
        # `or ""` also catches "description": null, which .get(field, "") would not.
        clean[field] = (clean.get(field) or "").strip()
    return clean


def too_thin(ticket):
    """True if there isn't enough text to triage."""
    return not ticket["description"] and len(words_in(ticket["subject"])) < MIN_SUBJECT_WORDS


def needs_human(reason):
    """What we return when the agent can't finish on its own.

    It has every key check_answer requires, so a person can confirm the ticket
    after choosing a real type, priority and owner.
    """
    return {"type": "needs human", "priority": "n/a", "primary_owner": "n/a",
            "secondary_owner": "none", "owner_clue": "", "duplicate": "n/a",
            "reasoning": reason, "questions": [], "user_story": "", "needs_human": True}


# ------------------------------------------------------------------ agent loop
def triage(system_prompt, ticket, all_tickets, log):
    """Run the agent loop for one ticket and return its answer as a dict."""
    tid = ticket["id"]
    if too_thin(ticket):
        return needs_human(f"No description and the subject has fewer than {MIN_SUBJECT_WORDS} "
                           "meaningful words, so there is not enough to triage. "
                           "Ask the reporter what happened and on which page.")
    ticket_text = (
        f"ID: {tid}\n"
        f"Type: {ticket['type']}\n"
        f"Subject: {ticket['subject']}\n"
        f"{ticket['description']}"
    )
    messages = [{"role": "user", "content": ticket_text}]
    log.write(tid, 0, "prompt", ticket_text)

    bad_answers = 0  # final answers that failed check_answer
    for step in range(1, MAX_STEPS + 1):
        # 1. Ask Claude.
        response = client.messages.create(
            model=MODEL,
            max_tokens=2000,
            system=system_prompt + TOOL_NOTE,
            tools=TOOLS,
            messages=messages,
        )
        log.write(tid, step, "response", {
            "stop_reason": response.stop_reason,
            "content": [block.model_dump() for block in response.content],
        })
        # Guardrail: the API rejects empty messages, so never send one back.
        # (Claude once replied with no content at all; this caused a 400 error.)
        if not response.content:
            log.write(tid, step, "error", "empty reply from Claude; asking again")
            continue

        # Keep Claude's whole reply (including any thinking) in the conversation.
        messages.append({"role": "assistant", "content": response.content})

        # 2. If Claude asked for a tool, run it and send the result back.
        tool_calls = [b for b in response.content if b.type == "tool_use"]
        if tool_calls:
            results = []
            for block in tool_calls:
                log.write(tid, step, "tool_call", {"name": block.name, "input": block.input})
                if block.name == "search_tickets":
                    found = search_tickets(block.input.get("query", ""), all_tickets, tid)
                    # Never send an empty result: say so in words instead.
                    content = json.dumps(found) if found else "No matching tickets found."
                    is_error = False
                else:
                    content, is_error = f"Unknown tool: {block.name}", True
                log.write(tid, step, "tool_result", content)
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": content, "is_error": is_error})
            messages.append({"role": "user", "content": results})
            continue

        # 3. Otherwise this should be the final answer. Check it.
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            answer = parse_json(text)
            problems = check_answer(answer, app_of(ticket))
        except json.JSONDecodeError:
            problems = ["reply was not valid JSON"]
        if not problems:
            answer = tidy_answer(answer, app_of(ticket))
            log.write(tid, step, "final", answer)
            return answer

        # 4. Guardrail: tell Claude what was wrong and let it try again.
        log.write(tid, step, "error", problems)
        bad_answers += 1
        if bad_answers >= 2:
            # One retry is enough: a second bad answer usually means it will keep failing.
            result = needs_human(f"Claude gave {bad_answers} bad answers in a row: "
                                 + "; ".join(problems))
            log.write(tid, step, "final", result)
            return result
        messages.append({"role": "user", "content":
                         "Your answer had problems: " + "; ".join(problems) +
                         ". Reply again with the corrected JSON only."})

    # 5. Guardrail: too many steps. Stop and hand it to a person.
    result = needs_human(f"Stopped after {MAX_STEPS} steps without a valid answer.")
    log.write(tid, MAX_STEPS, "final", result)
    return result


def matches(field, expected, got):
    """Compare Claude's answer with your label."""
    got = str(got).lower().strip()
    if isinstance(expected, list):  # several acceptable answers, e.g. ["Dayshawn", "Maya"]
        return any(matches(field, e, got) for e in expected)
    expected = expected.lower()
    if field == "primary_owner":
        return got == expected  # exact: "dayshawn" must equal "dayshawn"
    if field == "duplicate":
        return re.search(rf"\b{expected}\b", got) is not None  # the ticket ID appears
    if field == "type" and expected == "feature request":
        return "feature" in got
    return expected in got


FIELDS = ("type", "priority", "primary_owner", "duplicate")


def check_answer_key(answer_key, tickets, app):
    """Return a list of problems with an answer key you wrote (empty list = OK).

    Without this, a blank or misspelled answer would count as the agent's mistake.
    """
    problems = []
    for ticket in tickets:
        expected = answer_key.get(str(ticket["id"]), {})
        earlier = {str(t["id"]) for t in tickets if t["id"] < ticket["id"]}
        for field, allowed in {**valid_values(app), "duplicate": {"none"} | earlier}.items():
            values = expected.get(field, "?")
            for value in values if isinstance(values, list) else [values]:
                if str(value).lower() not in {a.lower() for a in allowed} | {"n/a"}:
                    problems.append(f"ticket {ticket['id']}: {field} is '{value}'")
    return problems


def run_once(system_prompt, tickets, answer_key, verbose, all_tickets):
    """Triage every ticket once. Eval runs never read or write memory,
    so scores stay comparable between versions.

    Returns {ticket_id: {field: (got, ok)}}, where ok is None if the field isn't scored.
    """
    # Clean both: the loop reads tickets, and the search tool reads all_tickets.
    tickets = [clean_ticket(t) for t in tickets]
    all_tickets = [clean_ticket(t) for t in all_tickets]
    log = AuditLog()
    results = {}
    failures_in_a_row = 0
    for ticket in tickets:
        if verbose:
            print("=" * 60)
            print(f"Ticket {ticket['id']}: {ticket['subject']}")
        try:
            result = triage(system_prompt, ticket, all_tickets, log)
            failures_in_a_row = 0
        except anthropic.APIError as error:
            log.write(ticket["id"], 0, "error", str(error))
            print(f"  Ticket {ticket['id']} skipped: {error}")
            failures_in_a_row += 1
            if failures_in_a_row >= 3:
                print("Claude API failed three times in a row, so stopping this run.")
                break
            continue
        if result.get("needs_human"):
            print(f"  Ticket {ticket['id']}: NEEDS HUMAN ({result['reasoning']})")

        if verbose:
            for key, value in result.items():
                print(f"  {key:15}: {value}")
            print("  --- vs answer key ---")

        expected = answer_key.get(str(ticket["id"]), {})
        results[ticket["id"]] = {}
        for field in FIELDS:
            got = result.get(field, "")
            # "n/a" (or missing) means you decided not to score this field for this ticket.
            if expected.get(field, "n/a") == "n/a":
                results[ticket["id"]][field] = (got, None)
                continue
            ok = matches(field, expected[field], got)
            results[ticket["id"]][field] = (got, ok)
            if verbose:
                mark = "MATCH   " if ok else "MISMATCH"
                print(f"  {mark} {field}: expected '{expected[field]}', got '{got}'")
    # Printed even when verbose is off: multi-run mode needs the warning too.
    not_triaged = [t["id"] for t in tickets if t["id"] not in results]
    if not_triaged:
        ids = ", ".join(str(i) for i in not_triaged)
        print(f"NOT TRIAGED: {ids}. These tickets have no answer, "
              "so the score below leaves them out.")
    if verbose:
        print(f"Log: {log.path}")
    return results


def summarize(all_runs, tickets, predicted):
    """Print how consistent each ticket was across several runs."""
    runs = len(all_runs)
    score, total, changed = 0, 0, []
    skipped = []
    print("=" * 60)
    print(f"Consistency over {runs} runs")
    for ticket in tickets:
        tid = ticket["id"]
        per_run = [r[tid] for r in all_runs if tid in r]
        print(f"\nTicket {tid}: {ticket['subject']}")
        varied = False
        for field in FIELDS:
            answers = [run[field] for run in per_run]
            oks = [ok for _, ok in answers if ok is not None]
            if field == "duplicate":
                # Duplicate answers are free text, so only judge scored ones by match.
                if not oks:
                    continue
                shown = ""
            else:
                values = [str(got).strip() for got, _ in answers]
                counts = {v: values.count(v) for v in values}
                shown = ", ".join(f"{v[:30]} x{n}" for v, n in counts.items())
                varied |= len(counts) > 1
            if oks:
                score += sum(oks)
                total += len(oks)
                varied |= 0 < sum(oks) < len(oks)
                result = f"matched {sum(oks)}/{len(oks)}"
            else:
                result = "not scored"
            print(f"  {field:14} {result:14} {shown}")
        if len(per_run) < runs:
            print(f"  ({runs - len(per_run)} run(s) skipped)")
            skipped.append(tid)

        if varied:
            changed.append(tid)
            print("  <-- gave different answers across runs")

    print("=" * 60)
    print(f"Overall score: {score}/{total} ({100 * score / max(total, 1):.0f}%)")
    print(f"Tickets that changed between runs: {', '.join(map(str, changed)) or 'none'}")
    if skipped:
        print(f"Tickets with skipped runs: {', '.join(map(str, skipped))}. The score leaves those runs out.")
    if predicted:
        right = sorted(set(predicted) & set(changed))
        print(f"You predicted:                     {', '.join(map(str, predicted))}")
        print(f"Predicted and changed:             {', '.join(map(str, right)) or 'none'}")


# ---------------------------------------------------------------- daily mode
SHOWN = ("type", "priority", "primary_owner", "secondary_owner", "duplicate")


def run_daily(inbox, memory, day):
    """Triage today's tickets using memory, then compare today with the previous day."""
    inbox = [clean_ticket(t) for t in inbox]
    log = AuditLog()
    # Duplicate search can see today's tickets and everything remembered from before.
    known = {t["id"] for t in inbox}
    all_tickets = inbox + [t for t in memory.as_tickets() if t["id"] not in known]

    failures_in_a_row = 0
    done = set()  # ids that got an answer; anything else in the inbox is NOT TRIAGED
    for ticket in inbox:
        print("=" * 60)
        print(f"Ticket {ticket['id']}: {ticket['subject']}")
        seen = memory.lookup(ticket)

        if seen and seen["last_seen"] == day and ticket["id"] in seen["ticket_ids"]:
            print("  Already triaged today, reusing it (no API call).")
            log.write(ticket["id"], 0, "reused_today", seen["result"])
            result = seen["result"]
        elif seen and seen["confirmed"]:
            # Safe to reuse: a human checked this answer.
            print(f"  SEEN BEFORE as ticket {seen['ticket_ids'][0]} on {seen['first_seen']}. "
                  f"Confirmed by a human on {seen['confirmed_on']}, so reusing it (no API call).")
            log.write(ticket["id"], 0, "memory_hit", seen["result"])
            result = seen["result"]
        else:
            if seen:
                # Not confirmed: yesterday's answer might be wrong, so don't trust it.
                print(f"  Seen before as ticket {seen['ticket_ids'][0]} on {seen['first_seen']}, "
                      "but never confirmed, so triaging it fresh.")
            # Only search the same app: another app's ticket can't be a duplicate.
            # Leave out copies of this same ticket. They share one saved answer, so
            # finding one would mark the ticket as a duplicate of itself.
            others = [t for t in all_tickets if app_of(t) == app_of(ticket)
                      and fingerprint(t) != fingerprint(ticket)]
            try:
                result = triage(load(RULES[app_of(ticket)]), ticket, others, log)
            except anthropic.AuthenticationError:
                print("Claude authentication failed. Check ANTHROPIC_API_KEY. Stopping triage.")
                break
            except anthropic.APIError as error:
                failures_in_a_row += 1
                log.write(ticket["id"], 0, "error", str(error))
                print(f"  Ticket {ticket['id']} skipped: {error}")
                if failures_in_a_row >= 3:
                    print("Claude API failed three times in a row. Claude looks down, so stopping triage.")
                    break
                continue
            failures_in_a_row = 0
            if seen and seen["result"]:
                changed = [f for f in ("type", "priority", "primary_owner")
                           if str(seen["result"].get(f)) != str(result.get(f))]
                if changed:
                    print(f"  NOTE: answer changed since last time on: {', '.join(changed)}")

        memory.remember(ticket, result, day)
        memory.save()
        if isinstance(memory, PgMemory):
            memory.mark_done(ticket["id"])
        done.add(ticket["id"])
        first = seen["ticket_ids"][0] if seen else ticket["id"]
        if first != ticket["id"]:
            result = {**result, "duplicate": first}
        for key in SHOWN:
            print(f"  {key:15}: {result.get(key)}")

    today, prev_day, prev_count = memory.counts(day)
    print("=" * 60)
    print(f"Today ({day}): {today} ticket(s).")
    if prev_day:
        print(f"Previous day ({prev_day}): {prev_count} ticket(s). Change: {today - prev_count:+d}.")
    else:
        print("No earlier day in memory to compare with yet.")
    waiting = memory.unconfirmed()
    if waiting:
        ids = ", ".join(str(e["ticket_ids"][-1]) for e in waiting)
        print(f"Waiting for a human to confirm: {ids}")
        print("Confirm one with:  python triage.py --confirm ID   (add --fix primary_owner=Maya to correct it)")
    # Counts tickets the API failed on AND tickets never reached because the loop stopped early.
    # dict.fromkeys drops repeats (the same id sent twice) but keeps inbox order.
    not_triaged = list(dict.fromkeys(t["id"] for t in inbox if t["id"] not in done))
    if not_triaged:
        ids = ", ".join(str(i) for i in not_triaged)
        print(f"NOT TRIAGED: {ids}. These tickets have no answer yet "
              "(some may never have been tried).")
        print("Run the same command again to retry them (tickets already done are reused, no API call).")
    print(f"Log: {log.path}")
    return not_triaged


def confirm(memory, ticket_id, fix_args, day):
    """Mark a remembered answer as checked by a human, with optional fixes."""
    fixes = {}
    for item in fix_args:
        field, _, value = item.partition("=")
        fixes[field.strip()] = value.strip()
    entry = memory.find_by_id(ticket_id)
    if entry is None:
        sys.exit(f"Ticket {ticket_id} isn't in memory yet. Run --daily first.")
    result = {**(entry["result"] or {}), **fixes}
    problems = check_answer(result, app_of(entry))
    if problems:
        sys.exit("Not confirmed: " + "; ".join(problems))
    memory.confirm(ticket_id, tidy_answer(result, app_of(entry)), day)
    memory.save()
    print(f"Ticket {ticket_id} confirmed" + (f" with fixes {fixes}." if fixes else "."))

def open_memory(path):
    """Use Postgres when DATABASE_URL is set, otherwise the JSON file."""
    url = os.environ.get("DATABASE_URL")
    return PgMemory(url) if url else Memory(path)


def main():
    parser = argparse.ArgumentParser(description="Triage tickets with Claude.")
    parser.add_argument("--runs", type=int, default=1, help="how many times to run every ticket")
    parser.add_argument("--holdout", action="store_true",
                        help="score the holdout tickets (11-15) instead of the practice tickets")
    parser.add_argument("--app", choices=sorted(RULES), default=DEFAULT_APP,
                        help="whose tickets to score")
    parser.add_argument("--predict", default="", help="ticket IDs you expect to change, e.g. 5,8,9,10")
    parser.add_argument("--daily", metavar="INBOX", help="triage a day's tickets WITH memory, e.g. inbox_day1.json")
    parser.add_argument("--confirm", type=int, metavar="ID", help="mark a remembered answer as checked by a human")
    parser.add_argument("--fix", action="append", default=[], metavar="FIELD=VALUE",
                        help="with --confirm: correct a field first, e.g. --fix primary_owner=Maya")
    parser.add_argument("--date", default=date.today().isoformat(),
                        help="pretend today is this date (YYYY-MM-DD), to try out several days")
    parser.add_argument("--memory", default="memory.json", help="memory file to use")
    args = parser.parse_args()
    memory_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), args.memory)

    # Load settings from a .env file (if there is one). This comes first because
    # DATABASE_URL decides which memory --confirm and --daily use.
    load_dotenv()

    if args.confirm is not None:
        # Confirming needs no API call.
        confirm(open_memory(memory_path), args.confirm, args.fix, args.date)
        return

    if args.app != DEFAULT_APP:
        if args.daily or args.holdout:
            sys.exit("--app only picks which tickets to score. Don't use it with --daily or --holdout.")
        name = args.app.replace("-", "_")
        tickets = load(f"{name}_tickets.json")
        answer_key = load(f"{name}_answer_key.json")
        # Before any call to Claude, so a mistake in the key costs nothing.
        problems = check_answer_key(answer_key, tickets, args.app)
        if problems:
            sys.exit(f"Fix {name}_answer_key.json first:\n  " + "\n  ".join(problems))

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("No ANTHROPIC_API_KEY found. Copy .env.example to .env and add your key.")
    global client
    client = anthropic.Anthropic(timeout=60, max_retries=2)  # reads ANTHROPIC_API_KEY automatically

    system_prompt = load(RULES[args.app])
    if args.daily:
        memory = open_memory(memory_path)
        # Before reading the inbox, so this run can't pick up tickets another run is sorting.
        if isinstance(memory, PgMemory) and not memory.start_run():
            print("Another agent run is still going, so this one is stopping.")
            return
        inbox = memory.open_tickets() if args.daily == "postgres" else load(args.daily)
        if run_daily(inbox, memory, args.date):
            sys.exit(1)
        return

    if args.app == DEFAULT_APP:
        tickets = load("tickets.json")
        answer_key = load("answer_key.json")
    all_tickets = list(tickets)  # every ticket Claude can check for duplicates

    if args.holdout:
        # Holdout tickets were written AFTER the prompt was tuned, so they test
        # whether the rules work on tickets the prompt was never fitted to.
        tickets = load("holdout_tickets.json")
        answer_key = load("holdout_answer_key.json")
        all_tickets += tickets
        print("Scoring the HOLDOUT tickets.")

    if args.runs == 1:
        # Normal mode: full output for one run.
        results = run_once(system_prompt, tickets, answer_key, verbose=True, all_tickets=all_tickets)
        oks = [ok for r in results.values() for _, ok in r.values() if ok is not None]
        print("=" * 60)
        print(f"Score: {sum(oks)}/{len(oks)}")
        return

    # Consistency mode: run everything N times, then show a summary.
    all_runs = []
    for i in range(args.runs):
        print(f"Run {i + 1} of {args.runs}...")
        all_runs.append(run_once(system_prompt, tickets, answer_key, verbose=False, all_tickets=all_tickets))
    predicted = [int(x) for x in args.predict.split(",") if x.strip()]
    summarize(all_runs, tickets, predicted)


if __name__ == "__main__":
    main()
