import { useCallback, useEffect, useState } from "react";
import { flushSync } from "react-dom";
import {
  confirmTicket, currentLogin, DEMO, forgetLogin, getAgentStatus, getTickets, logOut, restoreSamples,
} from "./api";
import Login from "./Login";
import NewTicket from "./NewTicket";
import "./App.css";

// The fields you can correct before confirming, and the values the API accepts.
const FIELDS = [
  { name: "type", label: "Type", choices: ["bug", "feature request", "working as intended", "needs human decision"] },
  { name: "priority", label: "Priority", choices: ["normal", "emergency"] },
  { name: "primary_owner", label: "Owner", choices: ["Dayshawn", "Maya"] },
];

// Front Desk Board's tickets go to a part of the app, not to a person.
const COMPONENT = {
  name: "primary_owner",
  label: "Component",
  choices: ["Schedule board", "Booking", "AI assist", "Billing", "Patient pages", "C# API"],
};

function fieldsFor({ app }) {
  return app === "front-desk-board" ? FIELDS.map((f) => (f.name === COMPONENT.name ? COMPONENT : f)) : FIELDS;
}

// For display only: the API still gets the lowercase value.
function capitalize(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// The filter buttons, in order. The style names are in App.css.
const KINDS = [
  { value: "bug", label: "Bugs", style: "kind-bug" },
  { value: "feature request", label: "Feature requests", style: "kind-feature" },
  { value: "working as intended", label: "Working as intended", style: "kind-intended" },
  { value: "needs human decision", label: "Needs human decision", style: "kind-decision" },
  { value: "not sorted", label: "Not sorted", style: "kind-unsorted" },
];

// The agent's saved answer decides this, so a ticket stays put while you correct it.
function kindOf({ result }) {
  return result.needs_human ? "not sorted" : result.type;
}

// The rest of the answer. Confirming approves these too, so they have to be visible.
const DETAILS = [
  { name: "duplicate", label: "Duplicate of" },
  { name: "secondary_owner", label: "Second owner" },
  { name: "owner_clue", label: "Owner clue" },
  { name: "user_story", label: "User story" },
];

// After a confirm, the next ticket opens with its button under the mouse. Ignore clicks for a
// moment, so a double-click can't confirm that one too.
const CONFIRM_PAUSE = 600;
let lastConfirmed = -CONFIRM_PAUSE;

function Ticket({ ticket, hidden, onConfirmed, onOutdated }) {
  const { result } = ticket;
  const id = ticket.ticket_ids[0];
  const fields = fieldsFor(ticket);
  const ownerLabel = fields.find((f) => f.name === "primary_owner").label;
  const [fixes, setFixes] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  // When the agent gave up, a person has to choose every field before confirming.
  const gaveUp = Boolean(result.needs_human);
  const unchosen = gaveUp && fields.some(({ name }) => !fixes[name]);

  async function confirm() {
    if (performance.now() - lastConfirmed < CONFIRM_PAUSE) return;
    const login = currentLogin();
    setSaving(true);
    setError("");
    try {
      await confirmTicket(id, result, fixes);
      if (login !== currentLogin()) return; // you logged out while it was saving
      lastConfirmed = performance.now();
      onConfirmed(id);
    } catch (err) {
      if (login !== currentLogin()) return;
      setError(err.message);
      setSaving(false);
      // The saved answer changed, so load it. Or your login ended, so ask for it again.
      if (err.status === 409 || err.status === 401) onOutdated();
    }
  }

  const details = gaveUp ? [] : DETAILS.filter(({ name }) => result[name]);
  const type = fixes.type ?? result.type;
  const emergency = (fixes.priority ?? result.priority) === "emergency";

  return (
    <section className="card ticket" hidden={hidden} aria-labelledby={`ticket-${id}`}>
      <div className="ticket-body">
        <header>
          <h2 id={`ticket-${id}`} tabIndex={-1}>
            <span className="id">#{ticket.ticket_ids.join(", #")}</span> {ticket.subject}
          </h2>
          <div className="tags">
            {emergency && <span className="tag tag-danger">Emergency</span>}
            {gaveUp ? (
              <span className="tag kind-unsorted">Not sorted</span>
            ) : (
              <span className={`tag ${KINDS.find((k) => k.value === type)?.style ?? ""}`}>{capitalize(type)}</span>
            )}
          </div>
        </header>
        <p className="description">{ticket.description}</p>

        <div className="reasoning">
          <div>
            <h3>Why</h3>
            <p>{result.reasoning}</p>

            {result.questions?.length > 0 && (
              <>
                <h3>Questions for the reporter</h3>
                <ul>
                  {result.questions.map((q) => (
                    <li key={q}>{q}</li>
                  ))}
                </ul>
              </>
            )}
          </div>

          {details.length > 0 && (
            <dl>
              {details.map(({ name, label }) => (
                <div key={name}>
                  <dt>{label.replace("Owner", ownerLabel).replace("owner", ownerLabel.toLowerCase())}</dt>
                  <dd>{capitalize(String(result[name]))}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </div>

      <footer>
        {unchosen && (
          <p className="hint">The agent couldn't sort this ticket. Choose a type, priority and {ownerLabel.toLowerCase()} to confirm it.</p>
        )}
        <div className="decision">
          {fields.map(({ name, label, choices }) => {
            // Keep the agent's own answer in the list even if it isn't a usual choice.
            const options = gaveUp || choices.includes(result[name]) ? choices : [result[name], ...choices];
            return (
              <label key={name}>
                {label}
                <select
                  value={fixes[name] ?? (gaveUp ? "" : result[name])}
                  disabled={saving}
                  onChange={(e) => setFixes({ ...fixes, [name]: e.target.value })}
                >
                  {gaveUp && <option value="" disabled>Choose…</option>}
                  {options.map((o) => (
                    <option key={o} value={o}>{capitalize(o)}</option>
                  ))}
                </select>
              </label>
            );
          })}
          <button onClick={confirm} disabled={saving || unchosen}>
            {saving ? "Confirming…" : "Confirm"}
          </button>
        </div>
        {error && <p className="notice notice-danger" role="alert">Could not confirm: {error}</p>}
      </footer>
    </section>
  );
}

// One row in the list. It shows the agent's saved answer, not changes you haven't confirmed.
function TicketRow({ ticket, open, onOpen }) {
  const { result } = ticket;
  const id = ticket.ticket_ids[0];
  const kind = KINDS.find((k) => k.value === kindOf(ticket));
  return (
    <li>
      <button id={`row-${id}`} className="row" aria-current={open || undefined} onClick={() => onOpen(id)}>
        <span className="row-title">
          <span className="id">#{ticket.ticket_ids.join(", #")}</span> {ticket.subject}
        </span>
        <span className="tags">
          {result.priority === "emergency" && <span className="tag tag-danger">Emergency</span>}
          <span className={`tag ${kind?.style ?? ""}`}>
            {result.needs_human ? "Not sorted" : capitalize(result.type)}
          </span>
        </span>
      </button>
    </li>
  );
}

const TABS = [
  { value: "review", label: "Review tickets" },
  { value: "new", label: "New ticket" },
];

function Tabs({ chosen, count, onChoose }) {
  // The arrow keys switch tabs, as people using a keyboard expect.
  function onKeyDown(e) {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const other = TABS.find(({ value }) => value !== chosen).value;
    onChoose(other);
    document.getElementById(`tab-${other}`).focus();
  }
  return (
    <div className="tabs" role="tablist" aria-label="Pages" onKeyDown={onKeyDown}>
      {TABS.map(({ value, label }) => (
        <button
          key={value}
          id={`tab-${value}`}
          className="tab"
          role="tab"
          aria-selected={chosen === value}
          aria-controls={`panel-${value}`}
          tabIndex={chosen === value ? 0 : -1}
          onClick={() => onChoose(value)}
        >
          {label}
          {value === "review" && count > 0 && <span className="count">{count}</span>}
        </button>
      ))}
    </div>
  );
}

// Only shows types that have tickets, plus the chosen one, so it can't vanish while in use.
function Filters({ tickets, chosen, onChoose }) {
  const count = (kind) => tickets.filter((t) => kindOf(t) === kind).length;
  const shown = KINDS.filter(({ value }) => value === chosen || count(value) > 0);
  return (
    <div className="filters" role="group" aria-label="Show tickets by type">
      <button className="filter" aria-pressed={chosen === null} onClick={() => onChoose(null)}>
        All <span className="count">{tickets.length}</span>
      </button>
      {shown.map(({ value, label, style }) => (
        <button
          key={value}
          className={`filter ${style}`}
          aria-pressed={chosen === value}
          onClick={() => onChoose(value)}
        >
          {label} <span className="count">{count(value)}</span>
        </button>
      ))}
    </div>
  );
}

// The demo's free server sleeps when nobody uses it, and takes about a minute to start.
const WAKE_TRIES = 24;
const WAKE_WAIT = 5_000;

export default function App() {
  const [loaded, setTickets] = useState(null); // null = still loading
  const [tab, setTab] = useState("review");
  const [kind, setKind] = useState(null); // the type to show, null = all
  const [openId, setOpenId] = useState(null); // the ticket you picked, null = none yet
  const [confirmedId, setConfirmedId] = useState(null); // the ticket just confirmed
  const [error, setError] = useState("");
  const [stuck, setStuck] = useState(0);
  const [wakeTries, setWakeTries] = useState(DEMO ? WAKE_TRIES : 0);
  const [restoring, setRestoring] = useState(false);
  const [loggedOut, setLoggedOut] = useState(false); // the API asked for a login
  const tickets = loggedOut ? null : loaded;
  const waking = !tickets && wakeTries > 0;

  const refresh = useCallback(() => {
    const login = currentLogin();
    Promise.all([getTickets(), getAgentStatus()])
      .then(([newTickets, status]) => {
        if (login !== currentLogin()) return; // this reply is for an older login
        setTickets(newTickets);
        setStuck(status.stuck);
        setError("");
      })
      .catch((err) => {
        if (login !== currentLogin()) return;
        if (err.status === 401) {
          forgetLogin();
          showLogin();
        } else setError(err.message);
      });
  }, []);

  function showLogin() {
    setLoggedOut(true);
    setTickets(null); // don't leave private tickets on the screen
    setError("");
    setStuck(0);
  }

  useEffect(() => {
    if (loggedOut) return; // nothing to load until you log in
    refresh(); // once right away
    const timer = setInterval(refresh, 60_000); // then again and again
    return () => clearInterval(timer); // stop when the page closes
  }, [refresh, loggedOut]);

  // While the demo wakes up, try again soon and don't show an error yet.
  useEffect(() => {
    if (!waking || !error) return;
    const timer = setTimeout(() => {
      setWakeTries((n) => n - 1);
      setError("");
      refresh();
    }, WAKE_WAIT);
    return () => clearTimeout(timer);
  }, [waking, error, refresh]);

  // Say that it worked, then hide the message.
  useEffect(() => {
    if (confirmedId === null) return;
    const timer = setTimeout(() => setConfirmedId(null), 5_000);
    return () => clearTimeout(timer);
  }, [confirmedId]);

  async function bringBackSamples() {
    setRestoring(true);
    try {
      await restoreSamples();
      refresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setRestoring(false);
    }
  }

  const visible = tickets?.filter((t) => kind === null || kindOf(t) === kind) ?? [];
  const picked = visible.some((t) => t.ticket_ids[0] === openId);
  // With nothing picked, a wide screen shows the first ticket and a phone shows only the list.
  const shownId = picked ? openId : visible[0]?.ticket_ids[0];

  function removeTicket(id) {
    const at = visible.findIndex((t) => t.ticket_ids[0] === id);
    const next = (visible[at + 1] ?? visible[at - 1])?.ticket_ids[0] ?? null;
    // Leave it alone if you opened another ticket while this one was saving.
    setOpenId((current) => (current === null || current === id ? next : current));
    setConfirmedId(id);
    setTickets((current) => current?.filter((t) => t.ticket_ids[0] !== id) ?? null);
  }

  // If the button you used is gone, move to the open ticket, so keyboard users keep their place.
  useEffect(() => {
    const active = document.activeElement;
    if (openId === null || (active !== document.body && active.offsetParent)) return;
    document.getElementById(`ticket-${openId}`)?.focus();
  }, [openId]);

  function backToList() {
    flushSync(() => setOpenId(null)); // show the list first, because hidden rows can't get focus
    document.getElementById(`row-${shownId}`)?.focus();
  }

  return (
    <main>
      <div className="page-head">
        <h1>Ticket review</h1>
        <Tabs chosen={tab} count={tickets?.length} onChoose={setTab} />
        {tickets && currentLogin() && (
          <button className="log-out" onClick={() => { logOut(); showLogin(); }}>Log out</button>
        )}
      </div>
      {/* The other tab is hidden, not removed, so nothing you typed is lost. */}
      <div id="panel-review" className="panel" role="tabpanel" aria-labelledby="tab-review" hidden={tab !== "review"}>
        {DEMO && (
          <p className="notice notice-info">
            This is a demo with made-up tickets. An AI agent sorted them, and you decide if it got
            them right. Try confirming one, or send your own. Other visitors can see what you send,
            so leave out anything private. The demo resets every night.{" "}
            <a href="https://github.com/Dayshawn21/triage-agent">See how it works</a>
          </p>
        )}
        {stuck > 0 && (
          <p className="notice notice-danger" role="alert">
            The agent may have stopped working. Tickets waiting too long: {stuck}. Ask your admin to
            check that it's running.
          </p>
        )}
        {error && !waking && (
          <p className="notice notice-danger" role="alert">Could not refresh: {error}</p>
        )}
        {loggedOut && <Login onLoggedIn={() => setLoggedOut(false)} />}
        {!tickets && !loggedOut && (waking || !error) && (
          <p className="card empty" role="status">
            {DEMO ? "Waking up the demo. This can take about a minute…" : "Loading tickets…"}
          </p>
        )}
        {tickets?.length > 0 && <Filters tickets={tickets} chosen={kind} onChoose={setKind} />}
        {tickets?.length > 0 && visible.length === 0 && (
          <p className="card empty" role="status">No tickets of this type are left to review.</p>
        )}
        {tickets?.length === 0 && (
          <div className="card empty">
            <p><strong>All caught up. Nothing needs a review.</strong></p>
            <p>New tickets show up here after the agent sorts them.</p>
            {DEMO && (
              <button onClick={bringBackSamples} disabled={restoring}>
                {restoring ? "Bringing them back…" : "Bring back the sample tickets"}
              </button>
            )}
          </div>
        )}
        {tickets?.length > 0 && (
          <div className="review" data-picked={picked} hidden={visible.length === 0}>
            <ul className="card list" aria-label="Tickets">
              {visible.map((t) => (
                <TicketRow
                  key={t.ticket_ids[0]}
                  ticket={t}
                  open={t.ticket_ids[0] === shownId}
                  onOpen={setOpenId}
                />
              ))}
            </ul>
            <div className="detail">
              <button className="back" onClick={backToList}>Back to all tickets</button>
              {/* Hidden, not removed, so changes you haven't confirmed yet aren't lost. */}
              {tickets.map((t) => (
                <Ticket
                  key={t.ticket_ids[0]}
                  ticket={t}
                  hidden={t.ticket_ids[0] !== shownId}
                  onConfirmed={removeTicket}
                  onOutdated={refresh}
                />
              ))}
            </div>
          </div>
        )}
      </div>
      <div id="panel-new" role="tabpanel" aria-labelledby="tab-new" hidden={tab !== "new"}>
        <NewTicket />
      </div>
      <div className="toast" role="status">
        {confirmedId !== null && <p className="notice notice-success">Ticket #{confirmedId} confirmed.</p>}
      </div>
    </main>
  );
}
