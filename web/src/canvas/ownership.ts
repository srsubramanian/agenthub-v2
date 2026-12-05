import type { Area, AreaInfo, Card, Workstream } from "../api/types";

/** The workstream a card belongs to: the one it names in its area, else the area's first. */
export function cardWorkstream(card: Card, areas: AreaInfo[]): Workstream | null {
  const area = areas.find((a) => a.id === card.area);
  const list = area?.workstreams ?? [];
  return list.find((w) => w.id === card.workstream) ?? list[0] ?? null;
}

export function ownedWorkstreams(areas: AreaInfo[], user: string): Workstream[] {
  return areas.flatMap((a) => (a.workstreams ?? []).filter((w) => w.owner === user));
}

/** An owner's canvas opens on the area of the first workstream they own. */
export function homeArea(areas: AreaInfo[], user: string): Area | null {
  return ownedWorkstreams(areas, user)[0]?.area ?? null;
}

/** Who may change the card on the team canvas: null if ``user`` may, else the owner's name. */
export function changeBlockedBy(card: Card, areas: AreaInfo[], user: string): string | null {
  const ws = cardWorkstream(card, areas);
  return ws?.owner && ws.owner !== user ? ws.owner : null;
}

export interface BreakIn {
  card: Card;
  reason: "team" | "mine";
}

const links = (c: Card) => [c.thread_id, ...(c.sources ?? []).map((s) => s.ref)];

/**
 * Cards from outside the open area that break into the viewer's view: anything at or above the
 * team-wide urgency line (for everyone), and anything that touches the viewer's own work: theirs by
 * owner or audience, or sharing a thread or source with a card in a workstream they own.
 */
export function breakIns(
  cards: Card[],
  areas: AreaInfo[],
  openArea: Area,
  user: string,
  threshold: number,
): BreakIn[] {
  const mine = new Set(ownedWorkstreams(areas, user).map((w) => w.id));
  const inMine = (c: Card) => {
    const ws = cardWorkstream(c, areas);
    return ws !== null && mine.has(ws.id);
  };
  const myLinks = new Set(cards.filter(inMine).flatMap(links));
  const out: BreakIn[] = [];
  for (const c of cards) {
    if (!c.area || c.area === openArea || inMine(c)) continue;
    if (c.urgency >= threshold) out.push({ card: c, reason: "team" });
    else if (
      mine.size > 0 &&
      (c.owner === user ||
        (c.audience ?? []).includes(user) ||
        links(c).some((l) => myLinks.has(l)))
    )
      out.push({ card: c, reason: "mine" });
  }
  return out.sort((a, b) => b.card.urgency - a.card.urgency);
}

export type Tone = "bad" | "warn" | "ok";

export function toneOf(urgency: number): Tone {
  return urgency >= 70 ? "bad" : urgency >= 40 ? "warn" : "ok";
}
