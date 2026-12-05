import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { InboxItem } from "../api/types";
import { InboxView } from "./InboxView";

const NOW = Date.parse("2026-12-05T12:00:00Z");

const item = (over: Partial<InboxItem>): InboxItem => ({
  id: "inbox-x",
  person: "priya.n",
  agent: "release",
  thread_id: "CHG-1042",
  kind: "review",
  title: "Hold Settlement 4.2",
  payload: {},
  approver: "priya.n",
  status: "open",
  created_at: "2026-12-05T11:48:00Z",
  ...over,
});

const ITEMS = [
  item({
    id: "hold",
    payload: {
      action: "hold_release",
      approver: "priya.n",
      reason: "Main has been red since 06:10",
      draft: { message: "Holding Settlement 4.2", channel: "#payments-core-releases" },
    },
  }),
  item({
    id: "q",
    kind: "question",
    title: "Who signs off UAT?",
    approver: null,
    payload: { why: "Owner missing" },
  }),
  item({ id: "n", kind: "notify", title: "Lena claimed Audit evidence", approver: null }),
];

test("filters by kind with counts", () => {
  render(<InboxView items={ITEMS} user="priya.n" now={NOW} error={null} onDecide={vi.fn()} />);
  const list = screen.getByRole("region", { name: "Inbox" });
  expect(
    within(list).getAllByRole("button", { name: /Hold Settlement|Who signs|Lena claimed/ }),
  ).toHaveLength(3);
  fireEvent.click(screen.getByRole("button", { name: /Questions/ }));
  expect(screen.getByRole("button", { name: /Questions/ })).toHaveAttribute("aria-pressed", "true");
  expect(within(list).queryByText("Hold Settlement 4.2")).not.toBeInTheDocument();
  expect(within(list).getByText("Who signs off UAT?")).toBeInTheDocument();
});

test("a review shows the draft and why, and Approve sends the decision with the comment", async () => {
  const onDecide = vi.fn().mockResolvedValue({});
  render(<InboxView items={ITEMS} user="priya.n" now={NOW} error={null} onDecide={onDecide} />);
  const detail = screen.getByRole("region", { name: "Inbox item" });
  expect(detail).toHaveTextContent("Main has been red since 06:10");
  expect(detail).toHaveTextContent("Holding Settlement 4.2");
  expect(detail).toHaveTextContent("Nothing is sent until @priya.n approves");
  fireEvent.change(within(detail).getByRole("textbox", { name: "Comment for the audit log" }), {
    target: { value: "ok, hold it" },
  });
  fireEvent.click(within(detail).getByRole("button", { name: "Approve" }));
  await waitFor(() => expect(onDecide).toHaveBeenCalledWith(ITEMS[0], "approve", "ok, hold it"));
});

test("a review says which role its approver holds", () => {
  const hold = item({ payload: { ...ITEMS[0].payload, approver_role: "release_manager" } });
  render(<InboxView items={[hold]} user="priya.n" now={NOW} error={null} onDecide={vi.fn()} />);
  const detail = screen.getByRole("region", { name: "Inbox item" });
  expect(detail).toHaveTextContent("Approver: @priya.n (release manager)");
});

test("only the named approver can decide a review", () => {
  render(<InboxView items={ITEMS} user="sam.k" now={NOW} error={null} onDecide={vi.fn()} />);
  const detail = screen.getByRole("region", { name: "Inbox item" });
  expect(detail).toHaveTextContent("Only @priya.n can decide this review.");
  expect(within(detail).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
});
