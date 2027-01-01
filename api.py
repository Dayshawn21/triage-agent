import hashlib
import hmac
import ipaddress
import os
import re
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

from demo import create_tables, demo_limit, restore_samples
from memory import APPS, DEFAULT_APP
from triage import check_answer, tidy_answer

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

# Where each app's issues go. The demo's tickets are made up, so they have no repository.
REPOS = {"front-desk-board": "Dayshawn21/front-desk-board"}

# When this is set, people need it to see or change tickets. The public demo and a copy
# on your own computer can leave it out.
REVIEW_PASSWORD = os.environ.get("REVIEW_PASSWORD", "").strip()
MIN_PASSWORD = 16  # long enough that guessing over the internet won't work
MAX_PASSWORD = 200  # the login form refuses anything longer
# Limits for a copy with a password. Every report costs money, because Claude reads it.
DAILY_REPORTS = 30  # from everyone together, in 24 hours
VISITOR_REPORTS = 5  # from one visitor, in 24 hours
WRONG_LOGINS = 5  # from one visitor, in 15 minutes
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


def logged_in(conn, request):
    return conn.execute("SELECT 1 FROM logins WHERE token_hash = %s AND expires_at > now()",
                        (token_hash(sent_token(request)),)).fetchone() is not None


def require_login(request: Request):
    if not REVIEW_PASSWORD or (request.method, request.scope["route"].path) in OPEN_TO_ALL:
        return
    with connect() as conn:
        if not logged_in(conn, request):
            raise HTTPException(status_code=401, detail="Log in to review tickets.")


def visitor_id(request):
    """The same text for every request from one visitor. It doesn't reveal their address."""
    address = request.client.host
    if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
        # On Render, client.host is Render's own proxy. Cloudflare sets this header itself.
        # Don't use X-Forwarded-For: visitors can put a made-up address in it.
        address = request.headers.get("cf-connecting-ip") or address
    try:
        ip = ipaddress.ip_address(address)
        if ip.version == 6:  # one home gets a whole /64 block, so count the block as one visitor
            address = str(ipaddress.ip_network((ip, 64), strict=False))
    except ValueError:
        pass  # not an IP address, so use it as it is
    return token_hash(f"visitor {address}")


@asynccontextmanager
async def update_tables(_):
    """Add anything missing before the first request, so new code works with an empty or older database."""
    check_settings()
    with connect() as conn:
        create_tables(conn)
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
def log_in(login: Login, request: Request):
    """Trade the password for a token that works for 12 hours."""
    if not REVIEW_PASSWORD:
        raise HTTPException(status_code=404, detail="Not Found")
    visitor = visitor_id(request)
    with connect() as conn:
        # One at a time, so many guesses sent together can't all get in under the limit.
        # Not lock 2: the agent holds that for its whole run, so logging in would have to wait.
        conn.execute("SELECT pg_advisory_xact_lock(3)")
        conn.execute("DELETE FROM wrong_logins WHERE tried_at < now() - interval '15 minutes'")
        wrong = conn.execute("SELECT count(*) AS total FROM wrong_logins WHERE visitor = %s",
                             (visitor,)).fetchone()["total"]
        if wrong >= WRONG_LOGINS:  # even for the right password, or guessing could go on
            raise HTTPException(
                status_code=429, detail="Too many wrong passwords. Wait 15 minutes, then try again.")
        # compare_digest takes the same time for any wrong password, so timing gives no hints.
        right = hmac.compare_digest(login.password.strip().encode(), REVIEW_PASSWORD.encode())
        if not right:
            conn.execute("INSERT INTO wrong_logins (visitor) VALUES (%s)", (visitor,))
    if not right:  # out here, because an error inside "with" would undo the INSERT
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
            """UPDATE tickets SET agent_result = result, result = %s, confirmed = true,
                   confirmed_on = %s, confirmed_at = now()
               WHERE %s = ANY(ticket_ids) RETURNING *""",
            (Jsonb(tidy_answer(result, row["app"])), date.today(), ticket_id)).fetchone()


@app.get("/tickets/confirmed")
def list_confirmed():
    """Tickets a person has confirmed, newest first. Older ones have no time, so they go last."""
    with connect() as conn:
        rows = conn.execute("""SELECT * FROM tickets WHERE confirmed
                               ORDER BY confirmed_at DESC NULLS LAST, confirmed_on DESC, ticket_ids DESC""").fetchall()
    return [{**row, "repo": REPOS.get(row["app"])} for row in rows]


class Issue(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    url: str = Field(max_length=300)  # empty removes a saved address
    shown: str | None  # the address that was on the person's screen


@app.post("/tickets/{ticket_id}/issue")
def save_issue(ticket_id: int, issue: Issue):
    """Remember which GitHub issue a ticket became. You make the issue on GitHub yourself."""
    with connect() as conn:
        row = conn.execute("SELECT app, confirmed, issue_url FROM tickets WHERE %s = ANY(ticket_ids) FOR UPDATE",
                           (ticket_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        if not row["confirmed"]:
            raise HTTPException(status_code=409, detail="Confirm this ticket first.")
        repo = REPOS.get(row["app"])
        if repo is None:
            raise HTTPException(status_code=400, detail="This ticket's app has no GitHub repository.")
        url = None
        if issue.url:
            # Only this repository's issues, so the page never links anywhere else.
            found = re.fullmatch(rf"https://github\.com/{re.escape(repo)}/issues/([0-9]+)(?:[?#].*)?",
                                 issue.url, re.IGNORECASE)
            if found is None:
                raise HTTPException(
                    status_code=400, detail=f"Use the issue's address, like https://github.com/{repo}/issues/12")
            url = f"https://github.com/{repo}/issues/{found[1]}"
        if row["issue_url"] not in (issue.shown, url):  # the same address again is fine
            raise HTTPException(
                status_code=409, detail="Someone else changed this ticket's issue. Check it, then try again.")
        conn.execute("UPDATE tickets SET issue_url = %s WHERE %s = ANY(ticket_ids)", (url, ticket_id))
        return {"issue_url": url}


class NewTicket(BaseModel):
    # Remove extra spaces first, so "   " counts as empty.
    model_config = ConfigDict(str_strip_whitespace=True)
    # The limits keep one huge ticket from costing a lot or blocking the agent.
    submit_id: str = Field(min_length=1, max_length=100)
    app: Literal[APPS] = DEFAULT_APP
    type: Literal["bug", "feature"]
    subject: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=10_000)
    website: str = ""  # a spam trap: people can't see this box, but spam bots fill in everything


def check_limits(conn, ticket, request):
    """Refuse a ticket that would go over the limits. A copy on your own computer has none."""
    if DEMO_DAILY_LIMIT and len(ticket.description) > DEMO_MAX_DESCRIPTION:
        raise HTTPException(
            status_code=400,
            detail=f"Descriptions in this demo can have up to {DEMO_MAX_DESCRIPTION} characters.")
    # One at a time, so two tickets sent together can't both take the last place.
    conn.execute("SELECT pg_advisory_xact_lock(1)")
    sent = conn.execute(
        """SELECT count(*) AS total FROM inbox
           WHERE created_at > now() - interval '24 hours' AND submit_id <> %s""",
        (ticket.submit_id,)).fetchone()["total"]
    if sent >= (DEMO_DAILY_LIMIT or DAILY_REPORTS):
        raise HTTPException(
            status_code=429,
            detail="This demo has reached its ticket limit for today. "
                   "You can still review and confirm the tickets here." if DEMO_DAILY_LIMIT else
                   "We've reached the limit for reports today. Please try again tomorrow.")
    if not REVIEW_PASSWORD or logged_in(conn, request):
        return
    conn.execute("UPDATE inbox SET visitor = NULL WHERE created_at < now() - interval '24 hours'")
    sent = conn.execute("SELECT count(*) AS total FROM inbox WHERE visitor = %s AND submit_id <> %s",
                        (visitor_id(request), ticket.submit_id)).fetchone()["total"]
    if sent >= VISITOR_REPORTS:
        raise HTTPException(
            status_code=429, detail="You've sent several reports today, thank you. Please try again tomorrow.")


@app.post("/inbox", status_code=201)
def create_ticket(ticket: NewTicket, request: Request):
    if ticket.website:
        # Say so, in case a password manager filled it in. The page empties it for the next try.
        raise HTTPException(status_code=400, detail="This looked like spam, so it wasn't saved. Please send it again.")
    with connect() as conn:
        if DEMO_DAILY_LIMIT or REVIEW_PASSWORD:
            check_limits(conn, ticket, request)
        conn.execute(
            """INSERT INTO inbox (submit_id, app, type, subject, description, visitor)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (submit_id) DO NOTHING""",
            (ticket.submit_id, ticket.app, ticket.type, ticket.subject, ticket.description,
             visitor_id(request) if REVIEW_PASSWORD else None))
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
