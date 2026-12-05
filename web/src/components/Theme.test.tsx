import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { initialTheme, useTheme } from "../theme";
import { HubNav, type View } from "./TopBar";

function Harness() {
  const [theme, setTheme] = useTheme();
  const [view, setView] = useState<View>("canvas");
  return (
    <main className="th-app" data-theme={theme}>
      <HubNav view={view} onView={setView} inboxCount={2} theme={theme} onTheme={setTheme} />
    </main>
  );
}

beforeEach(() => window.localStorage.clear());

test("the header toggle switches theme and remembers it", () => {
  window.localStorage.setItem("teamhub-theme", "dark");
  render(<Harness />);
  expect(screen.getByRole("main")).toHaveAttribute("data-theme", "dark");
  fireEvent.click(screen.getByRole("button", { name: "Light" }));
  expect(screen.getByRole("main")).toHaveAttribute("data-theme", "light");
  expect(screen.getByRole("button", { name: "Light" })).toHaveAttribute("aria-pressed", "true");
  expect(window.localStorage.getItem("teamhub-theme")).toBe("light");
  expect(initialTheme()).toBe("light");
});

test("nav shows the open inbox count and the current screen", () => {
  render(<Harness />);
  expect(screen.getByLabelText("2 open")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Inbox/ }));
  expect(screen.getByRole("button", { name: /Inbox/ })).toHaveAttribute("aria-current", "page");
});
