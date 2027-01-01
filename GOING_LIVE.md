# Going live with the private copy

This puts a second, private copy of the app online for real bug reports. Visitors can send a report. Only someone with the password can read them. The public demo keeps running, and the two share nothing but the code.

Do the parts in order. Front Desk Board gets its link last, after every test passes.

## What it costs

Prices checked on December 31, 2026.

| Part | Cost |
| --- | --- |
| API that never sleeps (Render) | $7 a month |
| Agent, every 30 minutes (Render) | about $1 a month, the minimum |
| Review page (Render) | free |
| Database (Neon) | free plan: 1 GB, and about 400 hours awake a month. The agent's schedule should use about 120. |
| Claude | depends on the number of reports. At most 30 are accepted in 24 hours, and you set the spending limit. |

**To save the $7,** change `plan: 0.5c-512mb` to `plan: free` under `feedback-api` in `render-private.yaml` before you start. The catch: after 15 quiet minutes the API goes to sleep, and the next visitor waits about a minute. Someone who already hit a bug may not wait.

## 1. Before you start

- [ ] Write 3 to 5 Front Desk Board tickets the agent has never seen, with the answers you expect. Score them without changing the rules first. This is the only honest test of how good it is.
- [ ] Send one ticket through the [public demo](https://triage-review.onrender.com), and check that the agent sorts it within 30 minutes.
- [ ] Read the privacy notice in `review-page/src/Report.jsx`. It speaks for you.

## 2. Claude API key

- [ ] In the [Claude Console](https://platform.claude.com/settings/workspaces), create a workspace called `front-desk-feedback`.
- [ ] Open the workspace, choose Spend limits, and set a monthly limit. $5 is a sensible start.
- [ ] Add an email notification below that limit, so you hear about it first.
- [ ] Create an API key in that workspace. Don't reuse the demo's key: this way, neither copy can use up the other's money.

## 3. Database

- [ ] On [Neon](https://neon.com), create a **new** project in an Ohio region. Don't reuse the demo's: the demo deletes its tickets every day.
- [ ] Copy the connection string, with connection pooling turned **off**. The agent uses a lock that pooling can break.

You don't need to create any tables. The API does that when it starts.

## 4. Render

- [ ] On [Render](https://dashboard.render.com), choose New, then Blueprint, and pick this repo and the `main` branch.
- [ ] Set **Blueprint Path** to `render-private.yaml`. If you skip this, Render makes a second demo instead.
- [ ] Check that the list shows three new services: `feedback-api`, `feedback-agent` and `feedback-review`. Stop if it wants to change any `triage-` service.
- [ ] Paste the connection string and the API key, then deploy.
- [ ] Open `feedback-api`, then Environment, and copy `REVIEW_PASSWORD` into your password manager. Render made it up, so nobody else has seen it.
- [ ] In Render's notification settings, turn on emails for failures. That's how you'll hear if the agent stops working.

If the agent's first run fails because the API wasn't ready yet, open `feedback-agent` and click Trigger Run.

## 5. Test it

Use the addresses Render shows for `feedback-api` and `feedback-review`.

**Strangers stay out**

- [ ] Run this. All 6 lines should say `ok`. It uses up your password guesses for 15 minutes, on purpose.

```powershell
python check_private.py https://YOUR-API.onrender.com https://YOUR-PAGE.onrender.com
```

- [ ] **Straight away**, open the review page on a phone using mobile data, not your Wi-Fi, and log in. It should work. If it says "Too many wrong passwords", the API sees everyone as one visitor, so one person could block all reports. Don't go further until that's fixed.
- [ ] Open the review page in a private window. It should only show the login form.

**A report goes all the way through**

- [ ] On the phone, open `https://YOUR-PAGE.onrender.com/report?app=front-desk-board` and send a made-up report.
- [ ] In `feedback-agent`, click Trigger Run, and check that it finishes without an error.
- [ ] Log in and find the report. Confirm it, with one correction.
- [ ] On the Confirmed tab, click "Draft a GitHub issue" and check that the title, label and text look right. You don't have to submit it. This link has never been opened on the real GitHub.
- [ ] Log out. The tickets should disappear.

## 6. Add the link to Front Desk Board

- [ ] Only now, add a "Report a bug" link to Front Desk Board that opens the `/report?app=front-desk-board` address. That's a change in the other repo.
- [ ] Click it on the live site, and check that the form opens.

For the first week, log in every day or two. Check the spending in the Claude Console too.

## If something goes wrong

| Problem | What to do |
| --- | --- |
| Spam, or you need to stop reports | In Render, suspend `feedback-api`. Reports stop straight away, and nothing is deleted. Remove the link from Front Desk Board too. |
| Someone may know the password | Change `REVIEW_PASSWORD` in `feedback-api`, then Environment (16 to 200 characters). This logs everyone out. |
| The API key leaked | Delete it in the Claude Console, make a new one, and paste it into `feedback-agent`. |
| The agent's runs fail | Open the run's log in `feedback-agent`. Reports wait in the database until a run works. |
| A new version broke something | In Render, open the service and roll back to the last deploy that worked. |

**Never** set `DEMO_DAILY_LIMIT` or run `demo.py` on the private copy. Together they delete every ticket.
