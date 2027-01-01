import { useState } from "react";
import { createTicket, DEMO } from "./api";

const EMPTY = { type: "bug", subject: "", description: "", website: "" };

// With "reportFor", this is the public form for one app. Without it, it's the reviewer's form.
export default function NewTicket({ reportFor }) {
  const [app, setApp] = useState(reportFor ?? "demo");
  const [form, setForm] = useState(EMPTY);
  // One id per ticket. Retrying a failed send reuses it, so the API won't save it twice.
  const [submitId, setSubmitId] = useState(() => crypto.randomUUID());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedId, setSavedId] = useState(null);

  function update(e) {
    setForm({ ...form, [e.target.name]: e.target.value });
  }

  async function submit(e) {
    e.preventDefault();
    setSaving(true);
    setError("");
    setSavedId(null);
    try {
      const saved = await createTicket({ ...form, app, submit_id: submitId });
      setSavedId(saved.id);
      setForm(EMPTY);
      setSubmitId(crypto.randomUUID()); // the next ticket needs its own id
    } catch (err) {
      setError(err.message);
      setForm((current) => ({ ...current, website: "" })); // you can't see this box to empty it
      // The first try was saved without the latest edits, so this version needs its own id.
      if (err.status === 409) setSubmitId(crypto.randomUUID());
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="card new-ticket" onSubmit={submit}>
      {!reportFor && <h2>New ticket</h2>}
      {!reportFor && !DEMO && (
        <label>
          App
          <select value={app} disabled={saving} onChange={(e) => setApp(e.target.value)}>
            <option value="demo">Sample team</option>
            <option value="front-desk-board">Front Desk Board</option>
          </select>
        </label>
      )}
      <label>
        Type
        <select name="type" value={form.type} disabled={saving} onChange={update}>
          <option value="bug">{reportFor ? "Something is broken" : "Bug"}</option>
          <option value="feature">{reportFor ? "An idea" : "Feature"}</option>
        </select>
      </label>
      <label>
        {reportFor ? "Short summary" : "Subject"}
        <input name="subject" value={form.subject} disabled={saving} onChange={update} maxLength={200} required />
      </label>
      <label>
        {reportFor ? "What happened, and what did you expect?" : "Description"}
        <textarea
          name="description"
          rows="4"
          value={form.description}
          disabled={saving}
          onChange={update}
          maxLength={DEMO ? 1000 : 10000}
          required
        />
      </label>
      {/* A spam trap. Bots fill it in, and the API refuses any ticket that has it. */}
      <label className="trap" aria-hidden="true">
        Leave this empty
        <input name="website" value={form.website} onChange={update} tabIndex={-1} autoComplete="off" />
      </label>
      <button disabled={saving}>{saving ? "Sending…" : reportFor ? "Send report" : "Submit ticket"}</button>
      {savedId !== null && (
        <p className="notice notice-success" role="status">
          {reportFor ? "Thank you. Your report was sent." : `Ticket #${savedId} submitted. ${DEMO
            ? "The agent runs every 30 minutes, so check back soon to see its answer."
            : "It will show up for review after the agent sorts it."}`}
        </p>
      )}
      {error && <p className="notice notice-danger" role="alert">Could not send: {error}</p>}
    </form>
  );
}
