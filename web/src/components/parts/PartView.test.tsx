import { render, screen } from "@testing-library/react";
import type { Part } from "../../api/types";
import { PartView, summarize } from "./PartView";

const NOW = Date.parse("2026-12-05T08:00:00Z");

test("status list names each status for screen readers", () => {
  const part: Part = {
    type: "status_list",
    items: [
      { label: "Main green", status: "fail", detail: "run-881" },
      { label: "Rollback plan", status: "ok" },
    ],
  };
  render(<PartView part={part} now={NOW} />);
  expect(screen.getByText("Main green").closest("li")).toHaveTextContent("Main green: fail");
  expect(summarize(part, NOW)).toBe("1 fail · 1 ok");
});

test("countdown is relative to now", () => {
  const part: Part = { type: "countdown", label: "Window opens", at: "2026-12-05T14:00:00Z" };
  render(<PartView part={part} now={NOW} />);
  expect(screen.getByText("in 6h")).toBeInTheDocument();
});

test("sparkline is labelled and stat shows its unit", () => {
  render(
    <>
      <PartView part={{ type: "sparkline", label: "Pass rate", points: [90, 91, 89] }} now={NOW} />
      <PartView
        part={{ type: "stat", label: "Budget", value: 38, unit: "%", tone: "neutral" }}
        now={NOW}
      />
    </>,
  );
  expect(screen.getByRole("img", { name: /Pass rate, from 90 to 89/ })).toBeInTheDocument();
  expect(screen.getByText("38%")).toBeInTheDocument();
});

test("an unknown part shows its fallback text", () => {
  const part = { type: "hologram", fallback: "Prod is 4.1.3" } as unknown as Part;
  render(<PartView part={part} now={NOW} />);
  expect(screen.getByText("Prod is 4.1.3")).toBeInTheDocument();
});

test("findings always carry the fixed label and their sources", () => {
  const part: Part = {
    type: "findings",
    items: [
      {
        text: "PR-415 merged shortly before the alert.",
        sources: [{ system: "scm", ref: "PR-415" }],
      },
    ],
  };
  render(<PartView part={part} now={NOW} />);
  expect(screen.getByText("Claude's findings · not checked by rules")).toBeInTheDocument();
  expect(screen.getByText(/PR-415 merged shortly/).closest("li")).toHaveTextContent("scm PR-415");
  expect(summarize(part, NOW)).toBeNull();
});
