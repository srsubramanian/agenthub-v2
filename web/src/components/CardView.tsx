import { sourceHref, useApiBase } from "../api/base";
import type { Card, CardAction, Source } from "../api/types";
import { relative } from "../canvas/time";
import { sameSelection, useEditing } from "../editing/context";
import { AskBox } from "./AskBox";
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
  const editing = useEditing();
  // Keep each part's index in the card so click-and-ask can point at it.
  const parts = (card.parts ?? [])
    .map((part, index) => ({ part, index }))
    .filter(({ part }) => part.type !== "action_bar");
  const summary =
    size === "tile" && !rich
      ? parts.map(({ part }) => summarize(part, now)).find((s): s is string => Boolean(s))
      : null;
  const previewing = !!card.id && !!editing?.previewIds.has(card.id);
  const cardSelection = { card_id: card.id ?? null, part_index: null };
  const askingCard = !!editing && sameSelection(editing.asking, cardSelection);
  const askingPart = (index: number) =>
    !!editing && sameSelection(editing.asking, { card_id: card.id ?? null, part_index: index });
  const showParts = (size !== "tile" || rich) && parts.length > 0;
  const partAsk = size !== "tile" && !!editing;
  const classes = [
    "th-card",
    `th-card--${size}`,
    card.urgency >= 70 ? "th-card--hot" : card.urgency >= 40 ? "th-card--warm" : "th-card--calm",
    dimmed ? "th-card--dimmed" : "",
    card.pinned ? "th-card--pinned" : "",
    card.private_edit_id ? "th-card--private" : "",
    previewing ? "th-card--preview" : "",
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

  const tone = card.urgency >= 70 ? "hot" : card.urgency >= 40 ? "warm" : "calm";
  return (
    <article className={classes} aria-label={card.title} data-urgency={card.urgency}>
      <div className="th-card__bar" aria-hidden="true">
        <span className="th-card__fill" style={{ width: `${Math.max(4, card.urgency)}%` }} />
      </div>
      <header className="th-card__head">
        <h3 className="th-card__title">{title}</h3>
        <span className="th-card__badges">
          {previewing && <span className="th-badge th-badge--preview">Preview</span>}
          {card.private_edit_id && !previewing && (
            <span className="th-badge th-badge--private">Only you see this</span>
          )}
          {card.pinned && <span className="th-badge">Pinned</span>}
          {mine && <span className="th-badge th-badge--me">You</span>}
          {size !== "hero" && (
            <span
              className={`th-card__urgency th-card__urgency--${tone}`}
              aria-label={`Urgency ${card.urgency}`}
            >
              {card.urgency}
            </span>
          )}
          {editing && card.id && (
            <button
              type="button"
              className="th-card__ask"
              aria-label={`Ask about ${card.title}`}
              title="Ask Claude to change this card"
              onClick={() => editing.startAsk(cardSelection)}
            >
              Ask <Arrow />
            </button>
          )}
        </span>
      </header>
      {askingCard && <AskBox label={`Ask about ${card.title}`} />}
      <div className="th-card__main">
        {size === "hero" ? (
          <div className="th-card__lead">
            <div>
              <p className="th-card__why">
                <strong>Why:</strong> {card.why}
              </p>
              {card.sources && card.sources.length > 0 && (
                <p className="th-card__chips">
                  <SourceList sources={card.sources} chips />
                </p>
              )}
            </div>
            <UrgencyRing value={card.urgency} tone={tone} />
          </div>
        ) : (
          <p className="th-card__why">{card.why}</p>
        )}
        {summary && <p className="th-card__summary">{summary}</p>}
        {showParts && (
          <div className="th-card__body">
            {(size === "tile" ? parts.slice(0, 2) : parts).map(({ part, index }) =>
              partAsk ? (
                <div
                  key={index}
                  className={`th-card__part${askingPart(index) ? " th-card__part--selected" : ""}`}
                >
                  <PartView part={part} now={now} />
                  <button
                    type="button"
                    className="th-card__part-ask"
                    aria-label={`Ask about part ${index + 1} of ${card.title}`}
                    title="Ask Claude to change this part"
                    onClick={() =>
                      editing?.startAsk({ card_id: card.id ?? null, part_index: index })
                    }
                  >
                    Ask
                  </button>
                  {askingPart(index) && <AskBox label={`Ask about part ${index + 1}`} />}
                </div>
              ) : (
                <PartView key={index} part={part} now={now} />
              ),
            )}
          </div>
        )}
        {size === "detail" && card.private_edit_id && editing && (
          <div className="th-card__private" role="group" aria-label="Your private change">
            <span>Only you see this change.</span>
            <button
              type="button"
              className="th-action th-action--primary"
              onClick={() => editing.share(card.private_edit_id!)}
            >
              Share with team
            </button>
            <button
              type="button"
              className="th-action"
              onClick={() => editing.discard(card.private_edit_id!)}
            >
              Discard
            </button>
          </div>
        )}
        {size === "detail" && <CardMeta card={card} now={now} />}
      </div>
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
          <dd>
            <SourceList sources={card.sources} />
          </dd>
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

/** Sources as text, or as links when they point somewhere the browser can open (reports,
 * screenshots and traces go through the hub, which hands out a fresh short-lived link). */
function SourceList({ sources, chips = false }: { sources: Source[]; chips?: boolean }) {
  const apiBase = useApiBase();
  return (
    <>
      {sources.map((s, i) => {
        const href = sourceHref(s.ref, apiBase);
        return (
          <span key={`${s.system}-${i}`} className="th-chip">
            {i > 0 && !chips && <span className="th-visually-hidden">, </span>}
            {href ? (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {s.system}
              </a>
            ) : (
              `${s.system}:${s.ref}`
            )}
          </span>
        );
      })}
    </>
  );
}

/** Actions offered for a card: the frame's list plus any action_bar part, without duplicates. */
export function cardActions(card: Card): CardAction[] {
  const fromParts = (card.parts ?? []).flatMap((p) => (p.type === "action_bar" ? p.actions : []));
  return [...new Set([...(card.actions ?? []), ...fromParts])].filter((a) => a !== "open_detail");
}

/** The hero's urgency as a ring: the arc is the score out of 100. */
function UrgencyRing({ value, tone }: { value: number; tone: string }) {
  const r = 24;
  const c = 2 * Math.PI * r;
  return (
    <span className={`th-ring th-ring--${tone}`} aria-label={`Urgency ${value}`} role="img">
      <svg viewBox="0 0 54 54" aria-hidden="true">
        <circle className="th-ring__track" cx="27" cy="27" r={r} />
        <circle
          className="th-ring__arc"
          cx="27"
          cy="27"
          r={r}
          strokeDasharray={`${(c * Math.min(100, value)) / 100} ${c}`}
          transform="rotate(-90 27 27)"
        />
      </svg>
      <span className="th-ring__value" aria-hidden="true">
        {value}
      </span>
    </span>
  );
}

export function Arrow() {
  return (
    <svg
      className="th-arrow"
      width="11"
      height="11"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <line x1="5" y1="12" x2="19" y2="12" />
      <polyline points="13 6 19 12 13 18" />
    </svg>
  );
}
