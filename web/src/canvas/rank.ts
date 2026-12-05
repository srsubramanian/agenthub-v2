import type { Area, AreaInfo, Card } from "../api/types";

export type Lens = "me" | "team";

/** Cards at or above this score get a tile in the main grid; quieter areas sit in the edge rail. */
export const ACTIVE_THRESHOLD = 25;
const ME_BOOST = 25;
const ACK_PENALTY = 40;
const PIN_BOOST = 1000;

export interface RankContext {
  lens: Lens;
  user: string;
  acknowledged?: ReadonlySet<string>;
}

export function concernsMe(card: Card, user: string): boolean {
  return card.owner === user || (card.audience ?? []).includes(user);
}

/** The lens changes what is ranked, never what data exists. */
export function score(card: Card, ctx: RankContext): number {
  let s = card.urgency;
  if (ctx.lens === "me" && concernsMe(card, ctx.user)) s += ME_BOOST;
  if (ctx.acknowledged?.has(card.id ?? "")) s -= ACK_PENALTY;
  if (card.pinned) s += PIN_BOOST;
  return s;
}

export function rankCards(cards: Card[], ctx: RankContext): Card[] {
  return [...cards].sort((a, b) => score(b, ctx) - score(a, ctx));
}

export interface AreaGroup {
  area: AreaInfo;
  cards: Card[]; // ranked
  top: number; // best score in the area, 0 when empty
}

export interface Layout {
  hero: Card | null; // the one expanded card
  active: AreaGroup[]; // areas with something worth a tile, hero's area first
  quiet: AreaGroup[]; // calm areas, shown in the edge rail
}

/** Group ranked cards by area and split loud areas from quiet ones. */
export function layoutCanvas(areas: AreaInfo[], cards: Card[], ctx: RankContext): Layout {
  const ranked = rankCards(cards, ctx);
  const byArea = new Map<Area, Card[]>();
  for (const c of ranked) {
    if (!c.area) continue;
    byArea.set(c.area, [...(byArea.get(c.area) ?? []), c]);
  }
  const groups: AreaGroup[] = areas.map((area) => {
    const list = byArea.get(area.id) ?? [];
    return { area, cards: list, top: list.length ? score(list[0], ctx) : 0 };
  });
  const hero = ranked.find((c) => c.area) ?? null;
  const sorted = [...groups].sort((a, b) => b.top - a.top);
  return {
    hero: hero && score(hero, ctx) >= ACTIVE_THRESHOLD ? hero : null,
    active: sorted.filter((g) => g.top >= ACTIVE_THRESHOLD),
    quiet: sorted.filter((g) => g.top < ACTIVE_THRESHOLD),
  };
}
