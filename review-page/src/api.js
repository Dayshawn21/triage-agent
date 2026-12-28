const API = import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8000";

// True only on the public demo.
export const DEMO = import.meta.env.VITE_DEMO === "true";

async function request(path, options) {
  let res;
  try {
    res = await fetch(`${API}${path}`, options);
  } catch {
    // The browser only says "Failed to fetch", which means it couldn't reach the API.
    throw new Error(
      "The ticket system isn't responding. Wait a minute, then try again. " +
        "If it still doesn't work, ask your admin to check that it's running."
    );
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = body?.detail;
    const error = new Error(
      Array.isArray(detail)
        ? detail.map((d) => d.msg ?? d).join("; ")
        : (detail ?? `The API returned ${res.status}`)
    );
    error.status = res.status;
    throw error;
  }
  return body;
}

export function getTickets() {
  return request("/tickets");
}

// "shown" is the answer on screen, so the API can refuse if it changed since.
export function confirmTicket(id, shown, fixes) {
  return request(`/tickets/${id}/confirm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shown, fixes }),
  });
}

export function createTicket(ticket) {
  return request("/inbox", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(ticket),
  });
}

export function restoreSamples() {
  return request("/demo/samples", { method: "POST" });
}

export function getAgentStatus() {
  return request("/agent-status");
}
