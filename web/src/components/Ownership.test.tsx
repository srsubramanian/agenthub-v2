import { fireEvent, render, screen, within } from "@testing-library/react";
import type { AreaInfo, Workstream } from "../api/types";
import { breakIns, homeArea } from "../canvas/ownership";
import { AREAS, card, snapshot } from "../test/fixtures";
import { TeamCanvas } from "./TeamCanvas";

const ws = (over: Partial<Workstream> & Pick<Workstream, "id" | "area" | "label">): Workstream => ({
  team: "payments-core",
  owner: null,
  backup: null,
  ...over,
});

const AREAS_WITH_OWNERS: AreaInfo[] = AREAS.map((a) => {
  if (a.id === "security")
    return {
      ...a,
      workstreams: [
        ws({
          id: "vuln-break-fixes",
          area: "security",
          label: "Vulnerability break-fixes",
          owner: "ana.r",
        }),
        ws({ id: "audit-evidence", area: "security", label: "Audit evidence" }),
      ],
    };
  if (a.id === "changes")
    return {
      ...a,
      workstreams: [ws({ id: "releases", area: "changes", label: "Releases", owner: "priya.n" })],
    };
  return { ...a, workstreams: [ws({ id: a.id, area: a.id, label: a.label })] };
});

const CARDS = [
  card({
    id: "rel",
    area: "changes",
    title: "Settlement 4.2 at risk",
    urgency: 60,
    owner: "priya.n",
  }),
  card({ id: "ci", area: "pipelines", thread_id: "run-881", title: "Main is red", urgency: 72 }),
  card({
    id: "vul",
    area: "security",
    workstream: "vuln-break-fixes",
    thread_id: "VUL-305",
    title: "Base image fix due in 3 days",
    why: "Its fix is in run-881",
    urgency: 52,
    sources: [{ system: "ci", ref: "run-881" }],
  }),
  card({
    id: "aud",
    area: "security",
    workstream: "audit-evidence",
    thread_id: "AUD-44",
    title: "Access review evidence",
    urgency: 26,
  }),
  card({ id: "jobs", area: "data_jobs", title: "Recon job healthy", urgency: 8 }),
];

const snap = (cards = CARDS) => snapshot(cards, { areas: AREAS_WITH_OWNERS, lead: "priya.n" });

test("an owner lands on their own area, with the rest of the team in a rail", () => {
  render(<TeamCanvas snapshot={snap()} user="ana.r" />);
  expect(screen.getByRole("heading", { name: "Security and compliance" })).toBeInTheDocument();
  expect(screen.getByText("Your area")).toBeInTheDocument();
  const rail = screen.getByRole("navigation", { name: "Other areas" });
  expect(within(rail).getByText("Data jobs")).toBeInTheDocument();
  expect(within(rail).queryByText("Security and compliance")).toBeNull();
  // Their own workstream is open; the other one in the area starts folded.
  expect(screen.getByRole("button", { name: /Vulnerability break-fixes/ })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  expect(screen.getByRole("button", { name: /Audit evidence/ })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  expect(screen.queryByText("Access review evidence")).toBeNull();
});

test("someone with no area lands on the team canvas and drills in by area", () => {
  render(<TeamCanvas snapshot={snap()} user="sam.k" />);
  expect(screen.getByLabelText("Team canvas")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Open Changes and releases" }));
  expect(screen.getByRole("heading", { name: "Changes and releases" })).toBeInTheDocument();
  const crumbs = screen.getByRole("navigation", { name: "Where you are" });
  fireEvent.click(within(crumbs).getByRole("button", { name: "Team canvas" }));
  expect(screen.getByLabelText("Team canvas")).toBeInTheDocument();
});

test("a row opens the detail panel beside the list; Escape steps back up one level", () => {
  render(<TeamCanvas snapshot={snap()} user="sam.k" />);
  fireEvent.click(screen.getByRole("button", { name: "Open Security and compliance" }));
  fireEvent.click(screen.getByRole("button", { name: /Base image fix due in 3 days/ }));
  expect(screen.getByRole("complementary", { name: "Card detail" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Base image fix due in 3 days/ })).toHaveAttribute(
    "aria-current",
    "true",
  );
  // Someone else owns this card's workstream.
  expect(screen.getByText(/Only ana.r can change this on the team canvas/)).toBeInTheDocument();
  expect(within(screen.getByRole("navigation", { name: "Where you are" })).getByText("VUL-305"));
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("complementary", { name: "Card detail" })).toBeNull();
  expect(screen.getByRole("heading", { name: "Security and compliance" })).toBeInTheDocument();
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.getByLabelText("Team canvas")).toBeInTheDocument();
});

test("anyone can claim an unowned workstream", () => {
  const onClaim = vi.fn();
  render(<TeamCanvas snapshot={snap()} user="sam.k" onClaim={onClaim} />);
  fireEvent.click(screen.getByRole("button", { name: "Open Security and compliance" }));
  expect(screen.queryByRole("button", { name: "Claim Vulnerability break-fixes" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Claim Audit evidence" }));
  expect(onClaim).toHaveBeenCalledWith(expect.objectContaining({ id: "audit-evidence" }));
});

test("work that touches yours, and team-wide emergencies, break into the rail", () => {
  const sev1 = card({
    id: "inc",
    area: "production_health",
    title: "Sev 1: payments failing",
    urgency: 96,
  });
  render(<TeamCanvas snapshot={snap([...CARDS, sev1])} user="ana.r" />);
  const needs = screen.getByRole("region", { name: "Needs you" });
  const items = within(needs).getAllByRole("button");
  expect(items[0]).toHaveTextContent("Team-wide · urgency 96");
  expect(items[1]).toHaveTextContent("Touches your work");
  expect(items[1]).toHaveTextContent("Main is red");
  fireEvent.click(items[1]);
  expect(screen.getByRole("heading", { name: "Pipelines" })).toBeInTheDocument();
  expect(screen.getByRole("complementary", { name: "Card detail" })).toBeInTheDocument();
});

test("break-ins: nothing of your own work for someone who owns nothing", () => {
  const got = breakIns(CARDS, AREAS_WITH_OWNERS, "changes", "sam.k", 85);
  expect(got).toEqual([]);
  expect(homeArea(AREAS_WITH_OWNERS, "sam.k")).toBeNull();
  expect(homeArea(AREAS_WITH_OWNERS, "priya.n")).toBe("changes");
});
