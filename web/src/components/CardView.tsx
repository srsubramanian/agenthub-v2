import type { Card } from "../api/types";
import { DefaultCard } from "./cards/DefaultCard";

// Map card kinds to renderers. Add new kinds here (see the add-card-type skill).
const RENDERERS: Partial<Record<Card["kind"], typeof DefaultCard>> = {};

export function CardView({ card, size }: { card: Card; size: "large" | "compact" }) {
  const Renderer = RENDERERS[card.kind] ?? DefaultCard;
  return (
    <article
      className={`th-card th-card--${size}`}
      aria-label={card.title}
      data-urgency={card.urgency}
    >
      <Renderer card={card} />
    </article>
  );
}
