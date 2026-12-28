import { useCallback, useEffect, useState } from "react";
import { confirmTicket, DEMO, getAgentStatus, getTickets, restoreSamples } from "./api";
import NewTicket from "./NewTicket";
import "./App.css";

// The fields you can correct before confirming, and the values the API accepts.
const FIELDS = [
  { name: "type", label: "Type", choices: ["bug", "feature request", "working as intended", "needs human decision"] },
  { name: "priority", label: "Priority", choices: ["normal", "emergency"] },
  { name: "primary_owner", label: "Owner", choices: ["Dayshawn", "Maya"] },
];

// For display only: the API still gets the lowercase value.
function capitalize(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// The rest of the answer. Confirming approves these too, so they have to be visible.
const DETAILS = [
  { name: "duplicate", label: "Duplicate of" },
  { name: "secondary_owner", label: "Second owner" },
  { name: "owner_clue", label: "Owner clue" },
  { name: "user_story", label: "User story" },
];

function Ticket({ ticket, onConfirmed, onOutdated }) {
  const { result } = ticket;
  const id = ticket.ticket_ids[0];
  const [fixes, setFixes] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  // When the agent gave up, a person has to choose every field before confirming.
  const gaveUp = Boolean(result.needs_human);
  const unchosen = gaveUp && FIELDS.some(({ name }) => !fixes[name]);

  async function confirm() {
    setSaving(true);
    setError("");
    try {
      await confirmTicket(id, result, fixes);
      onConfirmed(id);
    } catch (err) {
      setError(err.message);
      setSaving(false);
      if (err.status === 409) onOutdated(); // the saved answer changed, so load it
    }
  }

  const details = gaveUp ? [] : DETAILS.filter(({ name }) => result[name]);
  const emergency = (fixes.priority ?? result.priority) === "emergency";

  return (
    <section className="card ticket" aria-labelledby={`ticket-${id}`}>
      <header>
        <h2 id={`ticket-${id}`}>
          <span className="id">#{ticket.ticket_ids.join(", #")}</span> {ticket.subject}
        </h2>
        {emergency && <span className="tag tag-danger">Emergency</span>}
        {gaveUp && <span className="tag tag-warning">Not sorted</span>}
      </header>
      <p className="description">{ticket.description}</p>

      <div className="reasoning">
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

        {details.length > 0 && (
          <dl>
            {details.map(({ name, label }) => (
              <div key={name}>
                <dt>{label}</dt>
                <dd>{capitalize(String(result[name]))}</dd>
              </div>
            ))}
          </dl>
        )}
      </div>

      <footer>
        {unchosen && (
          <p className="hint">The agent couldn't sort this ticket. Choose a type, priority and owner to confirm it.</p>
        )}
        <div className="decision">
          {FIELDS.map(({ name, label, choices }) => {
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

// The demo's free server sleeps when nobody uses it, and takes about a minute to start.
const WAKE_TRIES = 24;
const WAKE_WAIT = 5_000;

export default function App() {
  const [tickets, setTickets] = useState(null); // null = still loading
  const [error, setError] = useState("");
  const [stuck, setStuck] = useState(0);
  const [wakeTries, setWakeTries] = useState(DEMO ? WAKE_TRIES : 0);
  const [restoring, setRestoring] = useState(false);
  const waking = !tickets && wakeTries > 0;

  const refresh = useCallback(() => {
    Promise.all([getTickets(), getAgentStatus()])
      .then(([newTickets, status]) => {
        setTickets(newTickets);
        setStuck(status.stuck);
        setError("");
      })
      .catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    refresh(); // once right away
    const timer = setInterval(refresh, 60_000); // then again and again
    return () => clearInterval(timer); // stop when the page closes
  }, [refresh]);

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

  function removeTicket(id) {
    setTickets((current) => current.filter((t) => t.ticket_ids[0] !== id));
  }

  return (
    <main>
      <div className="queue">
        <div className="page-head">
          <h1>Tickets to review{tickets && `: ${tickets.length}`}</h1>
          <a className="jump" href="#new-ticket">New ticket</a>
        </div>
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
        {!tickets && (waking || !error) && (
          <p className="card empty" role="status">
            {DEMO ? "Waking up the demo. This can take about a minute…" : "Loading tickets…"}
          </p>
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
        {tickets?.map((t) => (
          <Ticket key={t.ticket_ids[0]} ticket={t} onConfirmed={removeTicket} onOutdated={refresh} />
        ))}
      </div>
      <NewTicket />
    </main>
  );
}
