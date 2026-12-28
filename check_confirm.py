"""Can the agent overwrite an answer a person confirmed? Changes nothing."""
from pg_memory import PgMemory

memory = PgMemory("postgresql://postgres:localdev@127.0.0.1:6000/triage")
old = memory.find_by_id(21)
ticket = {"id": 21, "subject": old["subject"], "description": old["description"]}

memory.conn.execute("BEGIN")
memory.remember(ticket, {"primary_owner": "AGENT"}, "2026-12-26")
print("Owner after the agent saves:", memory.find_by_id(21)["result"]["primary_owner"])
memory.conn.execute("ROLLBACK")