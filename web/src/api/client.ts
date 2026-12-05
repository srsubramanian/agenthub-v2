import type { CanvasSnapshot, Card, LiveEvent } from "./types";

export async function fetchCanvas(apiBase: string, team: string): Promise<CanvasSnapshot> {
  const res = await fetch(`${apiBase}/v1/teams/${encodeURIComponent(team)}/canvas`);
  if (!res.ok) throw new Error(`canvas: ${res.status}`);
  return res.json();
}

export async function pinCard(apiBase: string, cardId: string, user: string): Promise<Card> {
  const res = await fetch(`${apiBase}/v1/cards/${encodeURIComponent(cardId)}/pin`, {
    method: "POST",
    headers: { "X-Teamhub-User": user },
  });
  if (!res.ok) throw new Error(`pin: ${res.status}`);
  return res.json();
}

/** Subscribe to live canvas events. Returns a function that closes the socket. */
export function subscribeLive(apiBase: string, onEvent: (e: LiveEvent) => void): () => void {
  const url = new URL("/v1/live", apiBase || window.location.origin);
  url.protocol = url.protocol.replace("http", "ws");
  const ws = new WebSocket(url);
  ws.onmessage = (msg) => onEvent(JSON.parse(msg.data) as LiveEvent);
  return () => ws.close();
}
