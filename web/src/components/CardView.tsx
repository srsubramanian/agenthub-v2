import type { Card, CardAction } from "../api/types";
import { relative } from "../canvas/time";
import { PartView, summarize } from "./parts/PartView";

export type CardSize = "hero" | "tile" | "detail";

/**
 * The fixed card frame. Every card shows its title and why line; the body is composed from catalog
 * parts. A hero card shows all its parts in place, a tile shows one summary line, the detail panel
 * shows everything plus the frame (owner, thread, sources, expiry).
 */
export function CardView({
  card,
  size,
  now,
  onOpen,
  dimmed = false,
  mine = false,
  rich = false,
}: {
  card: Card;
  size: CardSize;
  now: number;
  onOpen?: (card: Card) => void;
  dimmed?: boolean;
  mine?: boolean;
  /** A tile with room to spare shows its first two parts instead of a summary line. */
  rich?: boolean;
}) {
  const parts = (card.parts ?? []).filter((p) => p.type !== "action_bar");
  const summary =
    size === "tile" && !rich
      ? parts.map((p) => summarize(p, now)).find((s): s is string => Boolean(s))
      : null;
  const classes = [
    "th-card",
    `th-card--${size}`,
    card.urgency >= 70 ? "th-card--hot" : card.urgency >= 40 ? "th-card--warm" : "th-card--calm",
    dimmed ? "th-card--dimmed" : "",
    card.pinned ? "th-card--pinned" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const title =
    onOpen && size !== "detail" ? (
      <button type="button" className="th-card__open" onClick={() => onOpen(card)}>
        {card.title}
      </button>
    ) : (
      card.title
    );

  return (
    <article className={classes} aria-label={card.title} data-urgency={card.urgency}>
      <header className="th-card__head">
        <h3 className="th-card__title">{title}</h3>
        <span className="th-card__badges">
          {card.pinned && <span className="th-badge">Pinned</span>}
          {mine && <span className="th-badge th-badge--me">You</span>}
          <span className="th-card__urgency" aria-label={`Urgency ${card.urgency}`}>
            {card.urgency}
          </span>
        </span>
      </header>
      <p className="th-card__why">{card.why}</p>
      {summary && <p className="th-card__summary">{summary}</p>}
      {(size !== "tile" || rich) && parts.length > 0 && (
        <div className="th-card__body">
          {(size === "tile" ? parts.slice(0, 2) : parts).map((p, i) => (
            <PartView key={i} part={p} now={now} />
          ))}
        </div>
      )}
      {size === "detail" && <CardMeta card={card} now={now} />}
    </article>
  );
}

function CardMeta({ card, now }: { card: Card; now: number }) {
  return (
    <dl className="th-card__meta">
      <dt>Thread</dt>
      <dd>{card.thread_id}</dd>
      <dt>From</dt>
      <dd>{card.agent.replace("_", " ")} agent</dd>
      {card.owner && (
        <>
          <dt>Owner</dt>
          <dd>@{card.owner}</dd>
        </>
      )}
      {card.expires_at && (
        <>
          <dt>Leaves the canvas</dt>
          <dd>{relative(card.expires_at, now)}</dd>
        </>
      )}
      {card.sources && card.sources.length > 0 && (
        <>
          <dt>Sources</dt>
          <dd>{card.sources.map((s) => `${s.system}:${s.ref}`).join(", ")}</dd>
        </>
      )}
      {card.part_issues && card.part_issues.length > 0 && (
        <>
          <dt>Shown as text</dt>
          <dd>{card.part_issues.length} part(s) failed the catalog check</dd>
        </>
      )}
    </dl>
  );
}

/** Actions offered for a card: the frame's list plus any action_bar part, without duplicates. */
export function cardActions(card: Card): CardAction[] {
  const fromParts = (card.parts ?? []).flatMap((p) => (p.type === "action_bar" ? p.actions : []));
  return [...new Set([...(card.actions ?? []), ...fromParts])].filter((a) => a !== "open_detail");
}
