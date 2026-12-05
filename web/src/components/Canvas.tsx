import type { Card } from "../api/types";
import { CardView } from "./CardView";

/** Pinned first, then by urgency. Only the top card is large; the rest stay at the edge. */
export function sortCards(cards: Card[]): Card[] {
  return [...cards].sort(
    (a, b) => Number(b.pinned ?? false) - Number(a.pinned ?? false) || b.urgency - a.urgency,
  );
}

export function Canvas({ cards }: { cards: Card[] }) {
  if (cards.length === 0) return <p className="th-canvas__empty">All quiet.</p>;
  const [top, ...rest] = sortCards(cards);
  return (
    <section className="th-canvas" aria-label="Team canvas">
      <CardView card={top} size="large" />
      <div className="th-canvas__edge">
        {rest.map((c) => (
          <CardView key={c.id} card={c} size="compact" />
        ))}
      </div>
    </section>
  );
}
