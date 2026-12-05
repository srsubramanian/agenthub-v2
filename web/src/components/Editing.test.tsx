import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { App } from "../App";
import type { CanvasEdit, CanvasSnapshot } from "../api/types";
import { card, snapshot } from "../test/fixtures";

const RELEASE = card({
  id: "rel",
  area: "changes",
  title: "Settlement 4.2 at risk",
  urgency: 88,
  parts: [
    {
      type: "status_list",
      items: [
        { label: "Approved", status: "ok" },
        { label: "Main green", status: "fail" },
      ],
    },
  ],
});
const CI = card({ id: "ci", area: "pipelines", title: "Main is red", urgency: 72 });

function edit(over: Partial<CanvasEdit>): CanvasEdit {
  return {
    id: "edit_1",
    team: "payments-core",
    author: "priya.n",
    request: "",
    status: "preview",
    visibility: "private",
    summary: "",
    ops: [],
    issues: [],
    preview: [],
    ...over,
  } as CanvasEdit;
}

/** A tiny fake API: records calls and answers from the given handlers. */
function fakeApi(handlers: Record<string, (body: unknown) => unknown>) {
  const calls: { method: string; path: string; body: unknown; user: string | null }[] = [];
  vi.stubGlobal(
    "WebSocket",
    class {
      close() {}
    },
  );
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const path = new URL(url, "http://x").pathname;
      const method = init.method ?? "GET";
      const body = init.body ? JSON.parse(init.body as string) : undefined;
      const user = new Headers(init.headers).get("X-Teamhub-User");
      calls.push({ method, path, body, user });
      const handler = handlers[`${method} ${path}`];
      if (!handler) return new Response(JSON.stringify({ detail: "no route" }), { status: 404 });
      return new Response(JSON.stringify(handler(body)), { status: 200 });
    }),
  );
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

const CANVAS = "GET /v1/teams/payments-core/canvas";

test("click-and-ask on a part sends the selection and shows a preview with Keep/Share/Undo", async () => {
  let snap: CanvasSnapshot = snapshot([RELEASE, CI]);
  const filtered = {
    ...RELEASE,
    parts: [
      { type: "status_list" as const, items: [{ label: "Main green", status: "fail" as const }] },
    ],
  };
  const calls = fakeApi({
    [CANVAS]: () => snap,
    "POST /v1/teams/payments-core/ask": () =>
      edit({ summary: "Showed only the failing items.", preview: [filtered] }),
    "POST /v1/edits/edit_1/keep": () => {
      snap = snapshot([{ ...filtered, private_edit_id: "edit_1" }, CI], {
        my_edits: [edit({ status: "kept", summary: "Showed only the failing items." })],
      });
      return edit({ status: "kept" });
    },
  });
  render(<App team="payments-core" user="priya.n" apiBase="" />);
  const hero = await screen.findByRole("article", { name: "Settlement 4.2 at risk" });
  expect(hero).toHaveTextContent("Approved");

  fireEvent.click(
    within(hero).getByRole("button", { name: "Ask about part 1 of Settlement 4.2 at risk" }),
  );
  const box = within(hero).getByRole("textbox", { name: "Ask about part 1" });
  fireEvent.change(box, { target: { value: "only failing" } });
  fireEvent.submit(box.closest("form")!);

  const answer = await screen.findByRole("status", { name: "Assistant answer" });
  expect(answer).toHaveTextContent("Showed only the failing items.");
  const ask = calls.find((c) => c.path.endsWith("/ask"))!;
  expect(ask.body).toEqual({
    request: "only failing",
    selection: { card_id: "rel", part_index: 0 },
  });
  expect(ask.user).toBe("priya.n");
  const previewed = screen.getByRole("article", { name: "Settlement 4.2 at risk" });
  expect(previewed).toHaveTextContent("Preview");
  expect(previewed).not.toHaveTextContent("Approved");

  fireEvent.click(within(answer).getByRole("button", { name: "Keep for me" }));
  await waitFor(() =>
    expect(screen.getByRole("article", { name: "Settlement 4.2 at risk" })).toHaveTextContent(
      "Only you see this",
    ),
  );
  expect(screen.getByRole("button", { name: "Only you see 1 change" })).toBeInTheDocument();
});

test("chat bar asks about the whole canvas; Undo on a preview discards it", async () => {
  const calls = fakeApi({
    [CANVAS]: () => snapshot([RELEASE, CI]),
    "POST /v1/teams/payments-core/ask": () =>
      edit({ summary: "Hid 1 card", preview: [{ ...CI, hidden: true }] }),
    "POST /v1/edits/edit_1/discard": () => edit({ status: "discarded" }),
  });
  render(<App team="payments-core" user="priya.n" apiBase="" />);
  await screen.findByRole("article", { name: "Main is red" });
  const input = screen.getByRole("textbox", { name: "Describe a change to the canvas" });
  fireEvent.change(input, { target: { value: "hide cards below 80" } });
  fireEvent.submit(input.closest("form")!);
  await screen.findByText("Hid 1 card", { exact: false });
  expect(calls.find((c) => c.path.endsWith("/ask"))!.body).toEqual({
    request: "hide cards below 80",
    selection: null,
  });
  expect(screen.queryByRole("article", { name: "Main is red" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Undo" }));
  await screen.findByRole("article", { name: "Main is red" });
  expect(calls.some((c) => c.path === "/v1/edits/edit_1/discard")).toBe(true);
});

test("a real-world action shows as sent for review, with no Keep or Share", async () => {
  fakeApi({
    [CANVAS]: () => snapshot([RELEASE]),
    "POST /v1/teams/payments-core/ask": () =>
      edit({ status: "review_requested", approver: "priya.n", summary: "Drafted a hold." }),
  });
  render(<App team="payments-core" user="sam.k" apiBase="" />);
  const hero = await screen.findByRole("article", { name: "Settlement 4.2 at risk" });
  fireEvent.click(within(hero).getByRole("button", { name: "Ask about Settlement 4.2 at risk" }));
  const box = within(hero).getByRole("textbox", { name: "Ask about Settlement 4.2 at risk" });
  fireEvent.change(box, { target: { value: "hold the release" } });
  fireEvent.submit(box.closest("form")!);
  const answer = await screen.findByRole("status", { name: "Assistant answer" });
  expect(answer).toHaveTextContent("Approver: @priya.n");
  expect(within(answer).queryByRole("button", { name: "Share with team" })).toBeNull();
});
