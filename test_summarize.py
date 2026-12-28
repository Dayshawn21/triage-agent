from triage import summarize

def answer(kind):
    return {"type": (kind, True), "priority": ("normal", True),
            "primary_owner": ("Maya", True), "duplicate": ("none", None)}

tickets = [{"id": 1, "subject": "Skipped once, same answer"},
           {"id": 2, "subject": "Really changed"},
           {"id": 3, "subject": "Never changed"}]

all_runs = [
    {1: answer("bug"), 2: answer("bug"), 3: answer("bug")},
    {1: answer("bug"), 2: answer("needs human decision"), 3: answer("bug")},
    {2: answer("bug"), 3: answer("bug")},    # ticket 1 skipped
]
summarize(all_runs, tickets, [])