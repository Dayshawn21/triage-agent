import { useCallback, useEffect, useState } from "react";
import { currentLogin, getConfirmed, saveIssue } from "./api";
import { capitalize, fieldsFor, KINDS } from "./fields";
import { issueDraft } from "./issueDraft";

const same = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();

// The fields you corrected, or null when the agent's answer wasn't kept (older tickets).
function changesIn(ticket) {
  const { agent_result: agent, result } = ticket;
  return agent && fieldsFor(ticket).filter(({ name }) => !same(agent[name], result[name]));
}

// How often the agent was right.
function Score({ tickets }) {
  const scored = tickets.filter((t) => t.agent_result);
  if (scored.length === 0) return null;
  const gaveUp = scored.filter((t) => t.agent_result.needs_human).length;
  const corrected = scored.filter((t) => !t.agent_result.needs_human && changesIn(t).length > 0).length;
  const unknown = tickets.length - scored.length;
  return (
    <p className="notice notice-info">
      The agent sorted <strong>{scored.length - gaveUp - corrected} of {scored.length}</strong> correctly.
      Corrected by a person: {corrected}. Couldn't sort: {gaveUp}.
      {unknown > 0 && ` Not counted, because they were confirmed before the agent's answers were kept: ${unknown}.`}
    </p>
  );
}

function Issue({ ticket, onSaved, onOutdated, onLoginEnded }) {
  const id = ticket.ticket_ids[0];
  const [url, setUrl] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function save(address) {
    const login = currentLogin();
    setSaving(true);
    setError("");
    try {
      const { issue_url } = await saveIssue(id, ticket.issue_url, address);
      onSaved(id, issue_url);
      setUrl("");
    } catch (err) {
      if (login !== currentLogin()) return;
      if (err.status === 401) onLoginEnded();
      else setError(err.message);
      if (err.status === 409) onOutdated(); // show what it was changed to
    } finally {
      setSaving(false);
    }
  }

  return (
    <footer>
      {ticket.issue_url ? (
        <div className="issue">
          <a href={ticket.issue_url} target="_blank" rel="noreferrer">
            GitHub issue #{ticket.issue_url.split("/").pop()}
          </a>
          <button className="quiet" disabled={saving} onClick={() => save("")}>Remove link</button>
        </div>
      ) : (
        <>
          <p className="hint">
            <a href={issueDraft(ticket)} target="_blank" rel="noreferrer">Draft a GitHub issue</a>.
            This sends the report's text to GitHub, but nobody else sees it until you submit. Issues are
            public, so take out anything private first.
          </p>
          <form className="issue" onSubmit={(e) => { e.preventDefault(); save(url); }}>
            <label>
              Issue address
              <input
                type="url"
                value={url}
                placeholder={`https://github.com/${ticket.repo}/issues/…`}
                maxLength={300}
                disabled={saving}
                onChange={(e) => setUrl(e.target.value)}
                required
              />
            </label>
            <button disabled={saving}>{saving ? "Saving…" : "Save"}</button>
          </form>
        </>
      )}
      {error && <p className="notice notice-danger" role="alert">Could not save: {error}</p>}
    </footer>
  );
}

function ConfirmedTicket({ ticket, onSaved, onOutdated, onLoginEnded }) {
  const { result, agent_result: agent } = ticket;
  const id = ticket.ticket_ids[0];
  const changes = changesIn(ticket);
  const owner = fieldsFor(ticket).find((f) => f.name === "primary_owner").label;
  return (
    <li className="card ticket" aria-labelledby={`confirmed-${id}`}>
      <div className="ticket-body">
        <header>
          <h2 id={`confirmed-${id}`}>
            <span className="id">#{ticket.ticket_ids.join(", #")}</span> {ticket.subject}
          </h2>
          <div className="tags">
            {result.priority === "emergency" && <span className="tag tag-danger">Emergency</span>}
            <span className={`tag ${KINDS.find((k) => k.value === result.type)?.style ?? ""}`}>{capitalize(result.type)}</span>
          </div>
        </header>
        <p className="description">{ticket.description}</p>
        <div className="reasoning">
          <dl>
            <div><dt>{owner}</dt><dd>{result.primary_owner}</dd></div>
            <div><dt>Confirmed</dt><dd>{ticket.confirmed_on}</dd></div>
            <div>
              <dt>Agent's answer</dt>
              <dd>
                {!agent && "Not kept for this ticket"}
                {agent?.needs_human && "Couldn't sort it"}
                {agent && !agent.needs_human && (changes.length === 0
                  ? "Correct"
                  : changes.map(({ name, label }) => `${label}: ${capitalize(String(agent[name]))}, corrected to ${capitalize(result[name])}`).join(". "))}
              </dd>
            </div>
          </dl>
        </div>
      </div>
      {ticket.repo && result.type !== "working as intended" && (
        <Issue ticket={ticket} onSaved={onSaved} onOutdated={onOutdated} onLoginEnded={onLoginEnded} />
      )}
    </li>
  );
}

export default function Confirmed({ onLoginEnded }) {
  const [tickets, setTickets] = useState(null); // null = still loading
  const [error, setError] = useState("");

  const load = useCallback(() => {
    const login = currentLogin();
    getConfirmed()
      .then((loaded) => {
        setTickets(loaded);
        setError("");
      })
      .catch((err) => {
        if (login !== currentLogin()) return; // this reply is for an older login
        if (err.status === 401) onLoginEnded();
        else setError(err.message);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only load when the tab opens
  }, []);

  useEffect(load, [load]);

  function saved(id, url) {
    setTickets((current) => current.map((t) => (t.ticket_ids[0] === id ? { ...t, issue_url: url } : t)));
  }

  if (error) {
    return (
      <div className="card empty">
        <p role="alert">Could not load: {error}</p>
        <button onClick={() => { setError(""); load(); }}>Try again</button>
      </div>
    );
  }
  if (!tickets) return <p className="card empty" role="status">Loading tickets…</p>;
  if (tickets.length === 0) return <p className="card empty">No confirmed tickets yet.</p>;
  return (
    <>
      <Score tickets={tickets} />
      <ul className="confirmed">
        {tickets.map((t) => (
          <ConfirmedTicket
            key={t.ticket_ids[0]}
            ticket={t}
            onSaved={saved}
            onOutdated={load}
            onLoginEnded={onLoginEnded}
          />
        ))}
      </ul>
    </>
  );
}
