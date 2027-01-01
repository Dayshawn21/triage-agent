import hashlib
import hmac
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from demo import demo_limit, restore_samples
from memory import APPS, DEFAULT_APP
from triage import check_answer, load, tidy_answer

PAGE_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
if os.environ.get("PAGE_ORIGIN"):  # the hosted page, e.g. https://my-page.onrender.com
    PAGE_ORIGINS.append(os.environ["PAGE_ORIGIN"].rstrip("/"))

HOSTS = ["localhost", "127.0.0.1"]
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):  # Render sets this to the API's own address
    HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])

# Set only on the public demo: the most tickets all visitors together can send in 24 hours.
# Every ticket costs money, because Claude reads it.
DEMO_DAILY_LIMIT = demo_limit()
DEMO_MAX_DESCRIPTION = 1000

# When this is set, people need it to see or change tickets. The public demo and a copy
# on your own computer can leave it out.
REVIEW_PASSWORD = os.environ.get("REVIEW_PASSWORD", "").strip()
MIN_PASSWORD = 16  # long enough that guessing over the internet won't work
MAX_PASSWORD = 200  # the login form refuses anything longer
# The only requests that work without a login. Everything else needs one, including
# anything added later.
OPEN_TO_ALL = {("POST", "/inbox"), ("POST", "/login")}


def check_settings():
    """Stop, rather than start with everyone's reports open to the internet."""
    if REVIEW_PASSWORD and not MIN_PASSWORD <= len(REVIEW_PASSWORD) <= MAX_PASSWORD:
        raise RuntimeError(f"REVIEW_PASSWORD needs {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    if os.environ.get("RENDER_EXTERNAL_HOSTNAME") and not DEMO_DAILY_LIMIT and not REVIEW_PASSWORD:
        raise RuntimeError("Set REVIEW_PASSWORD. Without it, anyone could read the tickets.")


def token_hash(token):
    """Mixes in the password, so changing the password logs everyone out."""
    return hmac.new(REVIEW_PASSWORD.encode(), token.encode(), hashlib.sha256).hexdigest()


def sent_token(request):
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    return token if kind.lower() == "bearer" else ""


def require_login(request: Request):
    if not REVIEW_PASSWORD or (request.method, request.scope["route"].path) in OPEN_TO_ALL:
        return
    with connect() as conn:
        login = conn.execute("SELECT 1 FROM logins WHERE token_hash = %s AND expires_at > now()",
                             (token_hash(sent_token(request)),)).fetchone()
    if login is None:
        raise HTTPException(status_code=401, detail="Log in to review tickets.")


@asynccontextmanager
async def update_tables(_):
    """Add anything missing before the first request, so new code works with an older database."""
    check_settings()
    with connect() as conn:
        conn.execute(load("inbox.sql"))
    yield


app = FastAPI(lifespan=update_tables, dependencies=[Depends(require_login)])


@app.middleware("http")
async def only_our_page_can_change_things(request, call_next):
    """CORS stops other websites from reading replies, but not from sending requests.

    Browsers put the sending website in the Origin header, so refuse any other one.
    """
    origin = request.headers.get("origin")
    if request.method != "GET" and origin and origin not in PAGE_ORIGINS:
        return JSONResponse({"detail": "Requests from this website aren't allowed"}, status_code=403)
    return await call_next(request)


# Browsers block a page on one address from reading an API on another unless the
# API allows it. This allows the React page (npm run dev).
app.add_middleware(
    CORSMiddleware,
    allow_origins=PAGE_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)
# Only answer to the API's own names, so another website can't point its
# address here and read the tickets.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:localdev@127.0.0.1:6000/triage")


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


class Login(BaseModel):
    password: str = Field(max_length=MAX_PASSWORD)


@app.post("/login")
def log_in(login: Login):
    """Trade the password for a token that works for 12 hours."""
    if not REVIEW_PASSWORD:
        raise HTTPException(status_code=404, detail="Not Found")
    # compare_digest takes the same time for any wrong password, so timing gives no hints.
    if not hmac.compare_digest(login.password.strip().encode(), REVIEW_PASSWORD.encode()):
        raise HTTPException(status_code=403, detail="That password isn't right.")
    token = secrets.token_urlsafe(32)
    with connect() as conn:
        conn.execute("DELETE FROM logins WHERE expires_at < now()")
        conn.execute("INSERT INTO logins VALUES (%s, now() + interval '12 hours')", (token_hash(token),))
    return {"token": token}


@app.post("/logout", status_code=204)
def log_out(request: Request):
    with connect() as conn:
        conn.execute("DELETE FROM logins WHERE token_hash = %s", (token_hash(sent_token(request)),))


@app.get("/tickets")
def list_tickets():
    """Tickets to review: emergencies first, then the oldest ticket first."""
    with connect() as conn:
        # IS TRUE, so a ticket with no answer yet counts as not an emergency.
        return conn.execute(
            """SELECT * FROM tickets WHERE confirmed = false
               ORDER BY (result->>'priority' = 'emergency') IS TRUE DESC, ticket_ids""").fetchall()


class Fixes(BaseModel):
    """The only fields a person can correct."""
    model_config = ConfigDict(extra="forbid")
    type: str | None = None
    priority: str | None = None
    primary_owner: str | None = None


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shown: dict  # the answer that was on the person's screen
    fixes: Fixes


@app.post("/tickets/{ticket_id}/confirm")
def confirm_ticket(ticket_id: int, confirmation: Confirmation):
    with connect() as conn:
        # FOR UPDATE locks this one row, so the agent can't change it halfway through.
        row = conn.execute(
            "SELECT app, result, confirmed FROM tickets WHERE %s = ANY(ticket_ids) FOR UPDATE",
            (ticket_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        if row["confirmed"]:
            raise HTTPException(status_code=409, detail="Someone already confirmed this ticket.")
        if row["result"] != confirmation.shown:
            raise HTTPException(
                status_code=409,
                detail="The agent changed this answer after you opened it. "
                       "Check the new answer, then confirm again.")
        result = {**row["result"], **confirmation.fixes.model_dump(exclude_none=True)}
        problems = check_answer(result, row["app"])
        if problems:
            raise HTTPException(status_code=400, detail=problems)
        return conn.execute(
            """UPDATE tickets SET result = %s, confirmed = true, confirmed_on = %s
               WHERE %s = ANY(ticket_ids) RETURNING *""",
            (Jsonb(tidy_answer(result, row["app"])), date.today(), ticket_id)).fetchone()


class NewTicket(BaseModel):
    # Remove extra spaces first, so "   " counts as empty.
    model_config = ConfigDict(str_strip_whitespace=True)
    # The limits keep one huge ticket from costing a lot or blocking the agent.
    submit_id: str = Field(min_length=1, max_length=100)
    app: Literal[APPS] = DEFAULT_APP
    type: Literal["bug", "feature"]
    subject: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=10_000)


def check_demo_limits(conn, ticket):
    """Refuse a ticket that would go over the public demo's limits."""
    if len(ticket.description) > DEMO_MAX_DESCRIPTION:
        raise HTTPException(
            status_code=400,
            detail=f"Descriptions in this demo can have up to {DEMO_MAX_DESCRIPTION} characters.")
    # One at a time, so two tickets sent together can't both take the last place.
    conn.execute("SELECT pg_advisory_xact_lock(1)")
    sent = conn.execute(
        """SELECT count(*) AS total FROM inbox
           WHERE created_at > now() - interval '24 hours' AND submit_id <> %s""",
        (ticket.submit_id,)).fetchone()["total"]
    if sent >= DEMO_DAILY_LIMIT:
        raise HTTPException(
            status_code=429,
            detail="This demo has reached its ticket limit for today. "
                   "You can still review and confirm the tickets here.")


@app.post("/inbox", status_code=201)
def create_ticket(ticket: NewTicket):
    with connect() as conn:
        if DEMO_DAILY_LIMIT:
            check_demo_limits(conn, ticket)
        conn.execute(
            """INSERT INTO inbox (submit_id, app, type, subject, description)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (submit_id) DO NOTHING""",
            (ticket.submit_id, ticket.app, ticket.type, ticket.subject, ticket.description))
        saved = conn.execute(
            "SELECT id, status, app, type, subject, description FROM inbox WHERE submit_id = %s",
            (ticket.submit_id,)).fetchone()
        # An earlier try was saved, but the person changed the text before retrying.
        if any(saved[f] != getattr(ticket, f) for f in ("app", "type", "subject", "description")):
            raise HTTPException(
                status_code=409,
                detail=f"Your first try was already saved as ticket #{saved['id']}, without your "
                       "latest changes. To send this version as a separate ticket, submit again.")
        return {"id": saved["id"], "status": saved["status"]}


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


@app.post("/demo/samples", status_code=204)
def bring_back_samples():
    """Demo only: undo any changes to the sample tickets, so the next visitor has some to review."""
    if not DEMO_DAILY_LIMIT:
        raise HTTPException(status_code=404, detail="Not Found")
    with connect() as conn:
        restore_samples(conn, date.today())
