import { useState } from "react";
import { createTicket } from "./api";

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
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="ticket new-ticket" onSubmit={submit}>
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
        <input name="subject" value={form.subject} disabled={saving} onChange={update} required />
      </label>
      <label>
        Description
        <textarea name="description" rows="4" value={form.description} disabled={saving} onChange={update} required />
      </label>
      <button disabled={saving}>{saving ? "Submitting…" : "Submit ticket"}</button>
      {savedId !== null && <p role="status">Ticket #{savedId} submitted.</p>}
      {error && <p className="error" role="alert">Could not submit: {error}</p>}
    </form>
  );
}
