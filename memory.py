"""Memory for the triage agent: what it has seen before, and how many tickets came in each day.

Everything lives in one JSON file (memory.json):

{
  "tickets": {
    "<fingerprint>": {
      "ticket_ids": [21, 24],          every ID this same ticket has come in under
      "app": "demo",                   which app the ticket is about
      "subject": "...", "description": "...",
      "first_seen": "2026-12-16", "last_seen": "2026-12-17",
      "result": {...},                 the agent's (or a human's) triage answer
      "confirmed": false,              true only after a human checked it
      "confirmed_on": null
    }
  },
  "days": {"2026-12-16": ["<fingerprint>", ...]}   which tickets came in on each day
}

The safety rule: the agent only REUSES an answer that a human confirmed.
An unconfirmed answer from yesterday could be wrong, and reusing it would repeat
the mistake every day, so unconfirmed tickets are triaged fresh.
"""
import hashlib
import json
import os
import unicodedata


DEFAULT_APP = "demo"  # the made-up team the sample tickets are about
APPS = (DEFAULT_APP, "front-desk-board")  # the apps the API accepts tickets for


def app_of(ticket):
    """The app a ticket is about. Tickets saved before apps were recorded are the demo's."""
    return ticket.get("app") or DEFAULT_APP


def fingerprint(ticket):
    """Same app + subject + description (ignoring case and punctuation) = same ticket."""
    raw = unicodedata.normalize("NFC", f"{ticket['subject']} {ticket['description']}".lower())
    # Keep letters (L), accent marks (M) and numbers (N) from every language.
    kept = "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in raw)
    # If nothing is left (only emoji, for example), compare the text as it is.
    text = " ".join(kept.split()) or raw.strip()
    # The demo's tickets leave the app out, so the ones already saved still match.
    if app_of(ticket) != DEFAULT_APP:
        text = f"{app_of(ticket)}\n{text}"
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


class Memory:
    def __init__(self, path):
        self.path = path
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        else:
            self.data = {"tickets": {}, "days": {}}

    def save(self):
        # Write to a temp file first, so a crash halfway can't corrupt the memory.
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)

    def lookup(self, ticket):
        """The remembered entry for this ticket, or None if it's new."""
        return self.data["tickets"].get(fingerprint(ticket))

    def remember(self, ticket, result, day):
        """Store today's ticket and its answer. Never overwrites a confirmed answer."""
        fp = fingerprint(ticket)
        entry = self.data["tickets"].get(fp)
        if entry is None:
            entry = {"ticket_ids": [], "app": app_of(ticket), "subject": ticket["subject"],
                     "description": ticket["description"], "first_seen": day,
                     "result": None, "confirmed": False, "confirmed_on": None}
            self.data["tickets"][fp] = entry
        if ticket["id"] not in entry["ticket_ids"]:
            entry["ticket_ids"].append(ticket["id"])
        # A repeat under a new id on the SAME day must not overwrite the original's
        # answer (the original would inherit "duplicate: <itself>"). On a later day
        # a fresh answer replaces an unconfirmed old one, as before.
        repeat_same_day = (entry.get("last_seen") == day
                           and ticket["id"] != entry["ticket_ids"][0])
        entry["last_seen"] = day
        if not entry["confirmed"] and (entry["result"] is None or not repeat_same_day):
            entry["result"] = result
        # Record that this ticket came in today (a set, so reruns don't double count).
        today = self.data["days"].setdefault(day, [])
        if fp not in today:
            today.append(fp)
        return entry

    def find_by_id(self, ticket_id):
        for entry in self.data["tickets"].values():
            if ticket_id in entry["ticket_ids"]:
                return entry
        return None

    def confirm(self, ticket_id, fixes, day):
        """A human checked this answer. Apply any fixes and mark it confirmed."""
        entry = self.find_by_id(ticket_id)
        if entry is None:
            return None
        entry["result"] = {**(entry["result"] or {}), **fixes}
        entry["confirmed"] = True
        entry["confirmed_on"] = day
        return entry

    def counts(self, day):
        """(tickets today, the previous day that had tickets, how many it had)."""
        today = len(self.data["days"].get(day, []))
        earlier = sorted(d for d in self.data["days"] if d < day)
        if not earlier:
            return today, None, None
        prev = earlier[-1]
        return today, prev, len(self.data["days"][prev])

    def unconfirmed(self):
        return [e for e in self.data["tickets"].values() if not e["confirmed"]]

    def as_tickets(self):
        """Remembered tickets in the same shape as tickets.json, for duplicate search."""
        return [{"id": e["ticket_ids"][0], "app": app_of(e), "type": "", "subject": e["subject"],
                 "description": e["description"]} for e in self.data["tickets"].values()]
