import { useState } from "react";
import { createTicket, DEMO } from "./api";

const EMPTY = { type: "bug", subject: "", description: "" };

export default function NewTicket() {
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
      const saved = await createTicket({ ...form, submit_id: submitId });
      setSavedId(saved.id);
      setForm(EMPTY);
      setSubmitId(crypto.randomUUID()); // the next ticket needs its own id
    } catch (err) {
      setError(err.message);
      // The first try was saved without the latest edits, so this version needs its own id.
      if (err.status === 409) setSubmitId(crypto.randomUUID());
    } finally {
      setSaving(false);
    }
  }

  return (
    <form id="new-ticket" className="card new-ticket" onSubmit={submit}>
      <h2>New ticket</h2>
      <label>
        Type
        <select name="type" value={form.type} disabled={saving} onChange={update}>
          <option value="bug">Bug</option>
          <option value="feature">Feature</option>
        </select>
      </label>
      <label>
        Subject
        <input name="subject" value={form.subject} disabled={saving} onChange={update} maxLength={200} required />
      </label>
      <label>
        Description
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
      <button disabled={saving}>{saving ? "Submitting…" : "Submit ticket"}</button>
      {savedId !== null && (
        <p className="notice notice-success" role="status">
          Ticket #{savedId} submitted. {DEMO
            ? "The agent runs every 30 minutes, so check back soon to see its answer."
            : "It will show up for review after the agent sorts it."}
        </p>
      )}
      {error && <p className="notice notice-danger" role="alert">Could not submit: {error}</p>}
    </form>
  );
}
