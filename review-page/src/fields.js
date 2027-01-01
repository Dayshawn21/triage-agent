// The fields you can correct before confirming, and the values the API accepts.
const FIELDS = [
  { name: "type", label: "Type", choices: ["bug", "feature request", "working as intended", "needs human decision"] },
  { name: "priority", label: "Priority", choices: ["normal", "emergency"] },
  { name: "primary_owner", label: "Owner", choices: ["Dayshawn", "Maya"] },
];

// Front Desk Board's tickets go to a part of the app, not to a person.
const COMPONENT = {
  name: "primary_owner",
  label: "Component",
  choices: ["Schedule board", "Booking", "AI assist", "Billing", "Patient pages", "C# API"],
};

export function fieldsFor({ app }) {
  return app === "front-desk-board" ? FIELDS.map((f) => (f.name === COMPONENT.name ? COMPONENT : f)) : FIELDS;
}

// For display only: the API still gets the lowercase value.
export function capitalize(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// The filter buttons, in order. The style names are in App.css.
export const KINDS = [
  { value: "bug", label: "Bugs", style: "kind-bug" },
  { value: "feature request", label: "Feature requests", style: "kind-feature" },
  { value: "working as intended", label: "Working as intended", style: "kind-intended" },
  { value: "needs human decision", label: "Needs human decision", style: "kind-decision" },
  { value: "not sorted", label: "Not sorted", style: "kind-unsorted" },
];
