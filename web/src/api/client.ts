import type {
  CanvasEdit,
  CanvasSnapshot,
  Card,
  CardNote,
  DecisionAccepted,
  InboxItem,
  LiveEvent,
  Selection,
  Workstream,
} from "./types";

// The portal shell will supply an SSO token; until then the X-Teamhub-User header stands in.
const who = (user: string) => ({ "X-Teamhub-User": user });

async function send<T>(
  url: string,
  user: string,
  what: string,
  init: RequestInit = { method: "POST" },
): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { ...who(user), ...(init.body ? { "Content-Type": "application/json" } : {}) },
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep the status code
    }
    throw new Error(`${what}: ${detail}`);
  }
  return res.json() as Promise<T>;
}

export function fetchCanvas(apiBase: string, team: string, user: string): Promise<CanvasSnapshot> {
  return send(`${apiBase}/v1/teams/${encodeURIComponent(team)}/canvas`, user, "canvas", {
    method: "GET",
  });
}

export function pinCard(apiBase: string, cardId: string, user: string): Promise<Card> {
  return send(`${apiBase}/v1/cards/${encodeURIComponent(cardId)}/pin`, user, "pin");
}

export function unpinCard(apiBase: string, cardId: string, user: string): Promise<Card> {
  return send(`${apiBase}/v1/cards/${encodeURIComponent(cardId)}/unpin`, user, "unpin");
}

export function addNote(
  apiBase: string,
  cardId: string,
  user: string,
  text: string,
): Promise<CardNote> {
  return send(`${apiBase}/v1/cards/${encodeURIComponent(cardId)}/notes`, user, "note", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}

/** Claim an unowned workstream (takes effect at once), or release one ("undo"). */
export function setWorkstreamOwner(
  apiBase: string,
  team: string,
  wsId: string,
  user: string,
  command: "claim" | "release",
): Promise<Workstream> {
  const url = `${apiBase}/v1/teams/${encodeURIComponent(team)}/workstreams/${encodeURIComponent(wsId)}/${command}`;
  return send(url, user, command);
}

/** Ask the canvas assistant for a change. Returns a private preview (or a review request). */
export function askCanvas(
  apiBase: string,
  team: string,
  user: string,
  request: string,
  selection: Selection | null,
): Promise<CanvasEdit> {
  return send(`${apiBase}/v1/teams/${encodeURIComponent(team)}/ask`, user, "ask", {
    method: "POST",
    body: JSON.stringify({ request, selection }),
  });
}

export type EditCommand = "keep" | "share" | "discard" | "undo";

export function editCommand(
  apiBase: string,
  editId: string,
  user: string,
  command: EditCommand,
): Promise<CanvasEdit> {
  return send(`${apiBase}/v1/edits/${encodeURIComponent(editId)}/${command}`, user, command);
}

/** A person's inbox: reviews, questions and notices, newest first. */
export function fetchInbox(apiBase: string, user: string): Promise<InboxItem[]> {
  return send(`${apiBase}/v1/inbox/${encodeURIComponent(user)}`, user, "inbox", { method: "GET" });
}

export type Decision = "approve" | "edit" | "reject";

/** Decide a review. Nothing outside the hub changes until an executor acts on an approval. */
export function decideReview(
  apiBase: string,
  threadId: string,
  user: string,
  decision: Decision,
  comment: string | null,
): Promise<DecisionAccepted> {
  return send(`${apiBase}/v1/reviews/${encodeURIComponent(threadId)}/decision`, user, "decision", {
    method: "POST",
    body: JSON.stringify({ decision, reviewer: user, comment }),
  });
}

/** Subscribe to live canvas events. Returns a function that closes the socket. */
export function subscribeLive(apiBase: string, onEvent: (e: LiveEvent) => void): () => void {
  const url = new URL("/v1/live", apiBase || window.location.origin);
  url.protocol = url.protocol.replace("http", "ws");
  const ws = new WebSocket(url);
  ws.onmessage = (msg) => onEvent(JSON.parse(msg.data) as LiveEvent);
  return () => ws.close();
}
