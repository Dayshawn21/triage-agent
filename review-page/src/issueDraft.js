// Builds the link that opens GitHub's "new issue" form, already filled in. Nothing is posted
// until you submit it there.

const LABELS = { bug: "bug", "feature request": "enhancement", "needs human decision": "question" };
const MAX_URL = 7000; // GitHub refuses much longer addresses
const LINE = 90;

// A code block doesn't wrap long lines, so break them between words.
function wrap(text) {
  const long = new RegExp(`(.{1,${LINE}})(?: +|$)`, "g");
  return text.split("\n").map((line) => line.replace(long, "$1\n").trimEnd()).join("\n");
}

// Strangers write the reports. In a code block, GitHub shows their text as it is: @names notify
// nobody, and links and images do nothing. The fence is longer than any run of ` inside.
function codeBlock(text) {
  const longest = Math.max(2, ...(text.match(/`+/g) ?? []).map((run) => run.length));
  const fence = "`".repeat(longest + 1);
  return `${fence}text\n${text}\n${fence}`;
}

export function issueDraft({ repo, ticket_ids: ids, subject, description, result }) {
  const link = (report) => {
    const body = [
      `**Part of the app:** ${result.primary_owner}`,
      `**Priority:** ${result.priority}`,
      "**Report**",
      codeBlock(wrap(report)),
      `Ticket #\u200b${ids[0]}, sorted by my [triage agent](https://github.com/Dayshawn21/triage-agent) and checked by me.`,
    ].join("\n\n");
    const params = new URLSearchParams({ title: subject, body, labels: LABELS[result.type] ?? "" });
    return `https://github.com/${repo}/issues/new?${params}`;
  };
  let url = link(description);
  const letters = Array.from(description); // whole characters, so an emoji is never cut in half
  for (let keep = letters.length; url.length > MAX_URL && keep > 0; ) {
    keep = Math.floor(keep * 0.9);
    url = link(`${letters.slice(0, keep).join("")}\n\n(Shortened. The rest is in the ticket.)`);
  }
  return url;
}
