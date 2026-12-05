import type { Card } from "../../api/types";

export function DefaultCard({ card }: { card: Card }) {
  return (
    <>
      <h3 className="th-card__title">{card.title}</h3>
      <p className="th-card__why">{card.why}</p>
      {card.sources && card.sources.length > 0 && (
        <p className="th-card__sources">
          Sources: {card.sources.map((s) => `${s.system}:${s.ref}`).join(", ")}
        </p>
      )}
    </>
  );
}
