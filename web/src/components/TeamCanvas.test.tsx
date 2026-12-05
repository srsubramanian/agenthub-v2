import { fireEvent, render, screen, within } from "@testing-library/react";
import { card, snapshot } from "../test/fixtures";
import { TeamCanvas } from "./TeamCanvas";

const CARDS = [
  card({
    id: "rel",
    area: "changes",
    title: "Settlement 4.2 at risk",
    why: "Main red, window in 6h",
    urgency: 88,
    owner: "priya.n",
    parts: [{ type: "callout", tone: "warn", text: "Hold drafted at 16:00" }],
    actions: ["open_detail", "pin", "watch"],
  }),
  card({ id: "rel2", area: "changes", title: "Refunds 2.8 Thursday", urgency: 22 }),
  card({
    id: "ci",
    area: "pipelines",
    title: "Main is red",
    why: "Blocks tonight",
    urgency: 72,
    audience: ["sam.k"],
    parts: [{ type: "stat", label: "Pass rate", value: 91, unit: "%", tone: "neutral" }],
  }),
  card({ id: "jobs", area: "data_jobs", title: "Recon job healthy", urgency: 8 }),
];

test("strip shows the briefing and who is on call", () => {
  render(<TeamCanvas snapshot={snapshot(CARDS)} user="sam.k" />);
  expect(screen.getByLabelText("Briefing")).toHaveTextContent("Settlement 4.2 goes out tonight");
  expect(screen.getByLabelText("On call")).toHaveTextContent("Primary Priya N.");
});

test("only the most urgent card is expanded, and every card shows why", () => {
  render(<TeamCanvas snapshot={snapshot(CARDS)} user="sam.k" />);
  const hero = screen.getByRole("article", { name: "Settlement 4.2 at risk" });
  expect(hero).toHaveClass("th-card--hero");
  expect(hero).toHaveTextContent("Hold drafted at 16:00");
  expect(document.querySelectorAll(".th-card--hero")).toHaveLength(1);
  const tile = screen.getByRole("article", { name: "Main is red" });
  expect(tile).toHaveClass("th-card--tile");
  expect(tile).toHaveTextContent("Blocks tonight");
  expect(tile).toHaveTextContent("91%Pass rate");
});

test("calm areas sit in the quiet rail", () => {
  render(<TeamCanvas snapshot={snapshot(CARDS)} user="sam.k" />);
  const rail = screen.getByRole("region", { name: "Quiet areas" });
  expect(within(rail).getByText("Recon job healthy")).toBeInTheDocument();
  expect(within(rail).getAllByText("Nothing to report").length).toBeGreaterThan(0);
});

test("clicking a tile drills into the side panel, Escape closes it", () => {
  const onPin = vi.fn();
  render(<TeamCanvas snapshot={snapshot(CARDS)} user="sam.k" onPin={onPin} />);
  fireEvent.click(screen.getByRole("button", { name: "Settlement 4.2 at risk" }));
  const panel = screen.getByRole("complementary", { name: "Card detail" });
  expect(panel).toHaveTextContent("CHG-1042");
  expect(panel).toHaveTextContent("@priya.n");
  fireEvent.click(within(panel).getByRole("button", { name: "Pin to team canvas" }));
  expect(onPin).toHaveBeenCalledWith(expect.objectContaining({ id: "rel" }));
  expect(within(panel).getByRole("button", { name: "Watch" })).toBeDisabled();
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
});

test("Me lens re-ranks: my card becomes the hero, others dim", () => {
  render(<TeamCanvas snapshot={snapshot(CARDS)} user="sam.k" />);
  fireEvent.click(screen.getByRole("button", { name: "Me" }));
  expect(screen.getByRole("button", { name: "Me" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("article", { name: "Main is red" })).toHaveClass("th-card--hero");
  expect(screen.getByRole("article", { name: "Settlement 4.2 at risk" })).toHaveClass(
    "th-card--dimmed",
  );
});

test("empty canvas is calm", () => {
  render(<TeamCanvas snapshot={snapshot([])} user="sam.k" />);
  expect(screen.getByText("All quiet.")).toBeInTheDocument();
});

test("the hero's area sits in the middle of three columns", () => {
  render(<TeamCanvas snapshot={snapshot(CARDS)} user="sam.k" />);
  const cols = document.querySelectorAll(".th-grid > .th-col");
  expect(cols).toHaveLength(3);
  expect(cols[1].querySelector(".th-card--hero")).not.toBeNull();
});
