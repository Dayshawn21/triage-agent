// Run:  npm test
import assert from "node:assert/strict";
import test from "node:test";
import { issueDraft } from "./issueDraft.js";

const TICKET = {
  repo: "Dayshawn21/front-desk-board",
  ticket_ids: [31, 40],
  subject: "Wrong chair & time",
  description: "Booked chair 2.",
  result: { type: "bug", priority: "normal", primary_owner: "Booking" },
};
const draft = (changes) => new URL(issueDraft({ ...TICKET, ...changes }));

test("fills in the title, label and body", () => {
  const url = draft();
  assert.equal(url.origin + url.pathname, "https://github.com/Dayshawn21/front-desk-board/issues/new");
  assert.equal(url.searchParams.get("title"), "Wrong chair & time");
  assert.equal(url.searchParams.get("labels"), "bug");
  assert.match(url.searchParams.get("body"), /Booking[^]*normal[^]*```text\nBooked chair 2\.\n```/);
});

test("a report can't break out of its code block", () => {
  const body = draft({ description: "```\n@someone ![x](https://evil.example)\n````" }).searchParams.get("body");
  assert.ok(body.includes("`````text\n```\n@someone ![x](https://evil.example)\n````\n`````"));
});

test("long reports are shortened, without cutting an emoji in half", () => {
  const url = issueDraft({ ...TICKET, description: "😀".repeat(5000) });
  assert.ok(url.length <= 7000);
  const body = new URL(url).searchParams.get("body");
  assert.ok(body.includes("(Shortened."));
  assert.ok(!body.includes("\ufffd"));
});

test("long lines wrap and keep every word and blank line", () => {
  const words = Array.from({ length: 80 }, (_, n) => `word${n}`).join(" ");
  const body = draft({ description: `${words}\n\nLast line` }).searchParams.get("body");
  const report = body.split("```text\n")[1].split("\n```")[0];
  assert.ok(report.split("\n").every((line) => line.length <= 90));
  assert.equal(report.split("\n\n")[0].replaceAll("\n", " "), words);
  assert.ok(report.endsWith("\n\nLast line"));
});
