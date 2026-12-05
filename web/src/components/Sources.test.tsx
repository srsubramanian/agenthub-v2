import { render, screen } from "@testing-library/react";
import { ApiBaseContext, sourceHref } from "../api/base";
import { card } from "../test/fixtures";
import { CardView } from "./CardView";

test("sourceHref opens https and hub paths only", () => {
  expect(sourceHref("https://reports.example.test/1", "")).toBe("https://reports.example.test/1");
  expect(sourceHref("/v1/validation/artifacts?key=a.png", "https://hub")).toBe(
    "https://hub/v1/validation/artifacts?key=a.png",
  );
  expect(sourceHref("CHG-1042", "")).toBeNull();
  expect(sourceHref("javascript:alert(1)", "")).toBeNull();
});

test("validation card links its screenshot and trace through the hub", () => {
  const c = card({
    kind: "validation",
    area: "testing",
    title: "Prod validation failed: 1 of 48 tests",
    sources: [
      { system: "screenshot", ref: "/v1/validation/artifacts?key=pv/1-screenshot-1.png" },
      { system: "trace", ref: "/v1/validation/artifacts?key=pv/1-trace-2.zip" },
      { system: "jira", ref: "CHG-1042" },
    ],
  });
  render(
    <ApiBaseContext.Provider value="https://hub">
      <CardView card={c} size="detail" now={Date.now()} />
    </ApiBaseContext.Provider>,
  );
  expect(screen.getByRole("link", { name: "screenshot" })).toHaveAttribute(
    "href",
    "https://hub/v1/validation/artifacts?key=pv/1-screenshot-1.png",
  );
  expect(screen.getByRole("link", { name: "trace" })).toHaveAttribute("rel", "noopener noreferrer");
  expect(screen.getByText(/jira:CHG-1042/)).toBeInTheDocument();
});
