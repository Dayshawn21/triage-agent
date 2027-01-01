# Bug triage agent

This app sorts bug reports and feature requests for a web app team. Someone fills in a form. An AI agent decides what kind of ticket it is, how urgent it is, and who should own it. A supervisor then confirms or corrects the answer.

![The review page: a ticket the agent sorted, with its reasoning and a Confirm button, beside the new ticket form](docs/review-page.png)

This is a practice project. It runs on Kubernetes on my laptop, with a public demo on Render. I wrote the sample tickets and all the test tickets myself. I built it to learn how to take an AI agent from a script to something that runs on a schedule, handles failures, and keeps a person in charge.

**[Try the live demo](https://triage-review.onrender.com)**. It has no login. If nobody has used it for a while, it takes about a minute to wake up. The agent sorts new tickets every 30 minutes, and the demo resets every night.

## How it works

```mermaid
flowchart TD
    form["Ticket form - React"] --> api["API - FastAPI"]
    api --> inbox[("Postgres: inbox")]
    inbox --> agent["Agent - Kubernetes<br/>CronJob"]
    agent <--> claude["Claude"]
    agent --> tickets[("Postgres: tickets")]
    tickets --> review["Review page - React"]
    review -->|"confirm or correct, through<br/>the API"| tickets
```

1. A person enters a type, subject and description. The API saves the ticket in the inbox table as open.
2. Every 30 minutes, Monday to Friday, from 8:00 AM to 5:30 PM Central, a Kubernetes CronJob starts the agent.
3. The agent sends each open ticket to Claude with my triage rules. Claude can search the other tickets for duplicates. That search is its only tool, and it is read-only.
4. The agent checks Claude's answer, saves it in the tickets table, and then marks the inbox ticket done.
5. The supervisor sees the answer on the review page, with emergencies at the top, and can show just one type, such as bugs. They fix the type, priority or owner if needed, and confirm it.

This describes the version on my laptop. The live demo runs the same code, but a Render cron job starts the agent every 30 minutes, every day.

For each ticket, the agent gives:

- the type: bug, feature request, working as intended, or needs human decision
- the priority: emergency or normal
- the owner: front end owner or back end owner, and the clue that decided it
- any duplicate ticket it found
- its reasoning, and up to 3 questions for the person who reported it

## What happens when something goes wrong

| Problem | What the app does |
| --- | --- |
| Someone sends the same form twice | The page gives each new ticket its own ID. The database refuses a second ticket with that ID, so it is saved once. |
| Claude is down | The ticket stays open, and the next run tries it again. After 3 failures in a row, the agent stops calling Claude. |
| A run misses some tickets | The agent exits with code 1. Kubernetes tries once more, then marks the job Failed. |
| The agent stops running | The review page shows a warning when a ticket has been open for more than 45 minutes during work hours. The page checks every minute. |
| Claude gives a bad answer | The agent tells Claude what was wrong and asks again. After 2 bad answers, it marks the ticket as needing a human. |
| Two agent runs overlap | The second run stops before it reads any tickets, so the two runs don't both pay Claude for the same ticket. |
| The same ticket comes back later | The agent reuses the old answer only if a person confirmed it. If not, it asks Claude again. |
| The agent runs again after a person confirmed an answer | The confirmed answer is kept. The agent can't overwrite it. |

I tested an outage by giving the agent a bad API key. The ticket stayed open, and it was handled after I put the right key back. That test also showed me a problem: the failed run still reported success. I fixed it, so now a run that misses tickets fails where people can see it.

## Results

I wrote an answer key for my own tickets and scored the agent on type, priority, owner and duplicate.

| Tickets | Runs | Score |
| --- | --- | --- |
| 1 to 10, used to write the rules | 3 | 90/90 |
| 11 to 15, no longer unseen | 3 | 39/39 |
| 16 to 18, unseen | 1 | 8/10 |

The 8/10 is the most honest number, because the agent had never seen those tickets. It is also a very small test. The agent got the type wrong on ticket 16. It missed that ticket 18 was a duplicate, because the two tickets used different words for the same problem.

Tickets 11 to 15 started as unseen tickets. Then I changed one of their answers and changed the rules because of ticket 12, so they don't count as unseen anymore.

## How the score changed

| Version | Tickets | Score | What happened |
| --- | --- | --- | --- |
| v1.1 | 1 to 4, 1 run | 11/12 | A bug that saved records twice was marked normal, not emergency |
| v1.4 | 1 to 10, 3 runs | 89/90 | Two tickets got different answers in different runs |
| v1.5 | 1 to 10, 3 runs | 84/90 | A new owner rule was too broad and broke two other tickets |
| v1.6 | 1 to 10, 3 runs | 90/90 | I rewrote the owner rule |
| v2.0 | 1 to 10, 3 runs | 85/87 | I added the search tool. One run crashed on an empty reply, which I fixed |
| v2.2 | 1 to 10, 3 runs | 90/90 | Clearer rules for vague tickets and for duplicate records |

## What I learned

- Claude follows the exact words of a rule. "Breaks saving" didn't cover saving twice until I wrote that down.
- Fixing one ticket can break another. I run all the tickets again after each change to the rules.
- The same answer every time can still be wrong. One version gave the same wrong answers in all 3 runs.
- A failure must be easy to see. A run that misses tickets but reports success is worse than a crash, because nobody looks.
- Save first, then mark it done. If the agent stops between the two steps, the ticket is still open and gets another try.

## Known limits

- The Kubernetes version runs on one laptop. If the laptop is off or asleep, that agent doesn't run. The live demo doesn't depend on it.
- The API has no login, so anyone can confirm a ticket. The demo has a daily limit and a nightly reset, but the app is not ready for real users.
- The duplicate search only matches words, so it misses the same problem described in different words.
- The automated tests use a fake Claude. They don't check the real Claude API or the review page.

## Run it yourself

You need Python, Node.js, Docker Desktop with Kubernetes turned on, and a Claude API key. The commands are for Windows PowerShell.

### 1. Set up Python and your key

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Put your Claude API key in `.env`. Git ignores that file.

### 2. Start the database and create the tables

```powershell
docker compose up -d db
Get-Content schema.sql, inbox.sql | docker compose exec -T db psql -U postgres -d triage
```

The password in `compose.yaml` is only for this local practice database.

If you made your database before tickets recorded which app they are about, start the API once before you run the agent. That adds the missing column and keeps your tickets.

### 3. Start the API

```powershell
uvicorn api:app --port 8000
```

### 4. Start the page in a second window

```powershell
cd review-page
npm install
npm run dev
```

Open http://localhost:5173 and submit a ticket.

After you confirm a ticket, it moves to the Confirmed tab. That tab shows how often the agent was right, and for my own apps it links to a GitHub issue that's already filled in. You check and submit the issue on GitHub yourself.

To try the reviewer login, set a password of 16 to 200 characters before you start the API:

```powershell
$env:REVIEW_PASSWORD = "your long password"
```

Reading and confirming tickets then needs the password. Sending a ticket doesn't, so a copy with a password also has limits:

- One visitor can send 5 reports in 24 hours, and all visitors together can send 30. If you're logged in, only the total applies to you.
- After 5 wrong passwords in 15 minutes, a visitor has to wait.

The public bug report form is at http://localhost:5173/report?app=front-desk-board. It isn't part of the public demo, because everyone can read the tickets there.

On Render, the API won't start without a password unless it's the public demo.

### 5. Run the agent once, in a third window

```powershell
.venv\Scripts\activate
$env:DATABASE_URL = "postgresql://postgres:localdev@127.0.0.1:6000/triage"
python triage.py --daily postgres
```

The answer shows on the page within a minute.

### 6. Run it on a schedule in Kubernetes

```powershell
docker build -t triage-agent:v7 .
kubectl create secret generic triage-api-key --from-env-file=.env
kubectl create secret generic triage-db --from-literal=DATABASE_URL="postgresql://postgres:localdev@host.docker.internal:6000/triage"
kubectl apply -f pvc.yaml -f cronjob.yaml
```

To start a run now and not wait for the schedule:

```powershell
kubectl create job test-run --from=cronjob/triage-daily
kubectl logs -f job/test-run
```

## Put the demo online

`render.yaml` sets up a public demo on Render, with the database on Neon. The demo has no login, so it has its own limits:

- Visitors can send 20 tickets in any 24 hours in total, with up to 1,000 characters in each description.
- The first run after midnight Central clears visitors' tickets and puts the sample tickets back. It doesn't restart the 24-hour limit.
- If someone confirms every ticket, a button brings the samples back.

The agent runs every 30 minutes, every day, so visitors on evenings and weekends get an answer too.

1. In your Claude account, set a monthly spending limit and create a separate API key for the demo.
2. On [Neon](https://neon.com), create a free Postgres project in an Ohio region. Copy its connection string, with connection pooling turned off.
3. On [Render](https://render.com), choose New, then Blueprint, and pick this repo. Paste the connection string and API key when it asks.
4. When all three services are ready, open `triage-agent` in Render and click Trigger Run. This creates the tables and adds the samples.
5. Open the `triage-review` address. If the API was asleep, it takes about a minute to load.

Never use a database you care about for the demo, because the reset deletes its tickets.

## Tests

GitHub runs all of these on every pull request, with a temporary Postgres. They use a fake Claude, so they need no API key and cost nothing.

To run them yourself:

```powershell
python -m unittest test_triage.py test_memory.py
python break_it.py all
```

The first command runs 27 tests. The second breaks the agent in 6 ways, such as missing data, a timeout and Claude being down, and shows what it does.

To test the API, the demo reset and the agent with Postgres, start the database first (step 2 above). These 35 tests make their own database and delete it afterwards, so your tickets are safe.

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres:localdev@127.0.0.1:6000/triage"
python -m unittest test_database.py
```

To test the links that fill in a GitHub issue:

```powershell
cd review-page
npm test
```

To score the agent against my answer key (this calls Claude and costs money):

```powershell
python triage.py --runs 3
python triage.py --holdout --runs 3
python triage.py --app front-desk-board --runs 3
```

## Main files

| File | What it does |
| --- | --- |
| `prompt.txt` | The triage rules |
| `prompt_front_desk_board.txt` | The rules for tickets about my Front Desk Board app |
| `triage.py` | The agent, its checks, and the scoring |
| `pg_memory.py` | Saves tickets and answers in Postgres |
| `memory.py` | The older version, which saves to a JSON file |
| `api.py` | The API for the form and the review page |
| `review-page/` | The React form and review page |
| `schema.sql`, `inbox.sql` | The database tables |
| `demo.py`, `demo_tickets.json` | The demo's daily reset and sample tickets |
| `render.yaml` | Sets up the public demo on Render |
| `render-private.yaml`, `GOING_LIVE.md` | Set up the private copy for real reports |
| `check_private.py` | Checks that the private copy keeps strangers out |
| `compose.yaml` | Runs Postgres in Docker |
| `Dockerfile`, `cronjob.yaml`, `pvc.yaml` | Run the agent in Kubernetes |

Each run writes a log of every step to logs/: what was sent, what Claude answered, each search, and the final answer.
