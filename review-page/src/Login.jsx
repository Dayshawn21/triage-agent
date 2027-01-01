import { useState } from "react";
import { logIn } from "./api";

export default function Login({ onLoggedIn }) {
  const [password, setPassword] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  async function submit(e) {
    e.preventDefault();
    setSending(true);
    setError("");
    try {
      await logIn(password);
      onLoggedIn();
    } catch (err) {
      setError(err.message);
      setSending(false);
    }
  }

  return (
    <form className="card new-ticket" onSubmit={submit}>
      <h2>Log in to review tickets</h2>
      <p>You don't need to log in to send a ticket.</p>
      <label>
        Password
        <input
          type="password"
          autoComplete="current-password"
          value={password}
          disabled={sending}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
      </label>
      <button disabled={sending}>{sending ? "Logging in…" : "Log in"}</button>
      {error && <p className="notice notice-danger" role="alert">Could not log in: {error}</p>}
    </form>
  );
}
