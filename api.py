import os
from datetime import date

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from triage import check_answer

app = FastAPI()
# Browsers block a page on one address from reading an API on another unless the
# API allows it. This allows the React page (npm run dev).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:localdev@127.0.0.1:6000/triage")


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


@app.get("/tickets")
def list_tickets():
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM tickets WHERE confirmed = false ORDER BY ticket_ids").fetchall()


@app.post("/tickets/{ticket_id}/confirm")
def confirm_ticket(ticket_id: int, fixes: dict[str, str] = {}):
    with connect() as conn:
        # FOR UPDATE locks this one row, so the agent can't change it halfway through.
        row = conn.execute(
            "SELECT result FROM tickets WHERE %s = ANY(ticket_ids) FOR UPDATE",
            (ticket_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        result = {**(row["result"] or {}), **fixes}
        problems = check_answer(result)
        if problems:
            raise HTTPException(status_code=400, detail=problems)
        return conn.execute(
            """UPDATE tickets SET result = %s, confirmed = true, confirmed_on = %s
               WHERE %s = ANY(ticket_ids) RETURNING *""",
            (Jsonb(result), date.today(), ticket_id)).fetchone()

class NewTicket(BaseModel):
    # Remove extra spaces first, so "   " counts as empty.
    model_config = ConfigDict(str_strip_whitespace=True)
    submit_id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    description: str = Field(min_length=1)


@app.post("/inbox", status_code=201)
def create_ticket(ticket: NewTicket):
    with connect() as conn:
        conn.execute(
            """INSERT INTO inbox (submit_id, type, subject, description)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (submit_id) DO NOTHING""",
            (ticket.submit_id, ticket.type, ticket.subject, ticket.description))
        return conn.execute(
            "SELECT id, status FROM inbox WHERE submit_id = %s",
            (ticket.submit_id,)).fetchone()


@app.get("/agent-status")
def agent_status():
    """Count tickets the agent should have answered by now (work hours only)."""
    with connect() as conn:
        return conn.execute(
            """SELECT count(*) AS stuck FROM inbox
               WHERE status = 'open'
                 AND created_at < now() - interval '45 minutes'
                 AND extract(isodow FROM now() AT TIME ZONE 'America/Chicago') < 6
                 AND (now() AT TIME ZONE 'America/Chicago')::time
                     BETWEEN '08:45' AND '17:45'""").fetchone()