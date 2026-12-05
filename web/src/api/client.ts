import type { Card, LiveEvent } from "./types";

export async function fetchCards(apiBase: string, team: string): Promise<Card[]> {
  const res = await fetch(`${apiBase}/v1/cards?team=${encodeURIComponent(team)}`);
  if (!res.ok) throw new Error(`cards: ${res.status}`);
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
