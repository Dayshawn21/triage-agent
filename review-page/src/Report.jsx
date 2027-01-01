import { useEffect } from "react";
import NewTicket from "./NewTicket";

// The apps people can report a bug in, by the name in the link: /report?app=front-desk-board
const APPS = {
  "front-desk-board": { name: "Front Desk Board", url: "https://front-desk-board.vercel.app" },
};

export default function Report() {
  const id = new URLSearchParams(window.location.search).get("app");
  const app = Object.hasOwn(APPS, id) ? APPS[id] : null;
  const title = app ? `Report a bug in ${app.name}` : "This link doesn't work";

  useEffect(() => {
    document.title = title;
  }, [title]);

  return (
    <main className="report">
      <h1>{title}</h1>
      {app ? (
        <>
          <p className="notice notice-info">
            <strong>Leave out anything private</strong>, such as real names, health details and
            passwords. I read every report, and an AI (Claude) sorts them. I may describe the
            problem on GitHub, where anyone can see it.
          </p>
          <NewTicket reportFor={id} />
          <p><a href={app.url}>Back to {app.name}</a></p>
        </>
      ) : (
        <p>It doesn't say which app your report is about. Go back to the app and try its link again.</p>
      )}
    </main>
  );
}
