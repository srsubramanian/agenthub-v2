import type { AreaInfo, CanvasSnapshot, Card } from "../api/types";

export const AREAS: AreaInfo[] = [
  { id: "production_health", label: "Production health" },
  { id: "payment_flow", label: "Payment flow" },
  { id: "changes", label: "Changes and releases" },
  { id: "pipelines", label: "Pipelines" },
  { id: "testing", label: "Testing" },
  { id: "work_in_flight", label: "Work in flight" },
  { id: "environments", label: "Environments" },
  { id: "data_jobs", label: "Data jobs" },
  { id: "security", label: "Security and compliance" },
  { id: "people", label: "People and support" },
];

export const card = (over: Partial<Card>): Card => ({
  id: "c1",
  team: "payments-core",
  agent: "release",
  thread_id: "CHG-1042",
  kind: "info",
  area: "changes",
  title: "A card",
  why: "Because",
  urgency: 50,
  pinned: false,
  hidden: false,
  version: 1,
  parts: [],
  ...over,
});

export const snapshot = (cards: Card[], over: Partial<CanvasSnapshot> = {}): CanvasSnapshot => ({
  team: "payments-core",
  team_name: "Payments Core",
  briefing: { headline: "Settlement 4.2 goes out tonight", detail: "Main is red" },
  on_call: [{ role: "Primary", person: "Priya N." }],
  areas: AREAS,
  cards,
  break_in_urgency: 85,
  ...over,
});
