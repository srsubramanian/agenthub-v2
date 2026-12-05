import { render, screen } from "@testing-library/react";
import type { Card } from "../api/types";
import { Canvas } from "./Canvas";

const card = (over: Partial<Card>): Card =>
  ({
    id: "c1",
    team: "payments-core",
    agent: "release",
    thread_id: "CHG-1042",
    kind: "go_no_go",
    title: "Go/no-go",
    why: "Window opens in 20 minutes",
    urgency: 50,
    ...over,
  }) as Card;

test("most urgent card is the large one and shows why", () => {
  render(
    <Canvas
      cards={[
        card({ id: "a", title: "Low", urgency: 10 }),
        card({ id: "b", title: "High", urgency: 90, why: "Main is red" }),
      ]}
    />,
  );
  const high = screen.getByRole("article", { name: "High" });
  expect(high).toHaveClass("th-card--large");
  expect(high).toHaveTextContent("Main is red");
  expect(screen.getByRole("article", { name: "Low" })).toHaveClass("th-card--compact");
});

test("empty canvas is calm", () => {
  render(<Canvas cards={[]} />);
  expect(screen.getByText("All quiet.")).toBeInTheDocument();
});
