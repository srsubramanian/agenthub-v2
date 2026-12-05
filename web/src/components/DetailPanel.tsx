import { useEffect, useRef, useState } from "react";
import type { Card, CardAction, CardNote } from "../api/types";
import { relative } from "../canvas/time";
import type { AreaGroup } from "../canvas/rank";
import { CardView, cardActions } from "./CardView";

export type PanelContent = { kind: "card"; card: Card } | { kind: "area"; group: AreaGroup };

const ACTION_LABELS: Record<CardAction, string> = {
  open_detail: "Open",
  pin: "Pin to team canvas",
  watch: "Watch",
  ask_owner: "Ask the owner",
  open_source: "Open source",
  acknowledge: "Seen it",
};

/** Actions wired in this step; the rest show disabled until their backend lands. */
const WIRED: ReadonlySet<CardAction> = new Set(["pin", "acknowledge"]);

export function DetailPanel({
  content,
  now,
  onClose,
  onOpen,
  onAction,
  acknowledged,
  notes = [],
  onAddNote,
  blockedBy = null,
}: {
  content: PanelContent;
  now: number;
  onClose: () => void;
  onOpen: (card: Card) => void;
  onAction: (action: CardAction, card: Card) => void;
  acknowledged: ReadonlySet<string>;
  notes?: CardNote[];
  onAddNote?: (card: Card, text: string) => void;
  /** The workstream owner, when someone else owns this card's workstream. */
  blockedBy?: string | null;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [content, onClose]);

  const title = content.kind === "card" ? "Card detail" : content.group.area.label;
  return (
    <aside className="th-panel" aria-label={title}>
      <div className="th-panel__head">
        <h2 className="th-panel__title" tabIndex={-1} ref={heading}>
          {title}
        </h2>
        <button type="button" className="th-panel__close" onClick={onClose} aria-label="Close">
          ✕
        </button>
      </div>
      {content.kind === "card" ? (
        <>
          <CardView card={content.card} size="detail" now={now} />
          <div className="th-actions" role="group" aria-label="Actions">
            {cardActions(content.card).map((a) => {
              const done = a === "acknowledge" && acknowledged.has(content.card.id ?? "");
              const label = a === "pin" && content.card.pinned ? "Unpin" : ACTION_LABELS[a];
              return (
                <button
                  key={a}
                  type="button"
                  className="th-action"
                  disabled={!WIRED.has(a) || done}
                  title={WIRED.has(a) ? undefined : "Coming in a later step"}
                  onClick={() => onAction(a, content.card)}
                >
                  {label}
                </button>
              );
            })}
          </div>
          {blockedBy && (
            <p className="th-panel__rights">
              Only {blockedBy} can change this on the team canvas. You can ask, watch and add notes.
            </p>
          )}
          <Notes
            card={content.card}
            now={now}
            notes={notes.filter((n) => n.card_id === content.card.id)}
            onAdd={onAddNote}
          />
        </>
      ) : (
        <div className="th-panel__list">
          {content.group.cards.map((c) => (
            <CardView key={c.id} card={c} size="tile" now={now} onOpen={onOpen} />
          ))}
        </div>
      )}
    </aside>
  );
}

/** Team notes on a card. Notes go straight to the team canvas (no private stage). */
function Notes({
  card,
  now,
  notes,
  onAdd,
}: {
  card: Card;
  now: number;
  notes: CardNote[];
  onAdd?: (card: Card, text: string) => void;
}) {
  const [text, setText] = useState("");
  return (
    <section className="th-notes" aria-label="Team notes">
      <h3 className="th-notes__title">Team notes</h3>
      {notes.length === 0 ? (
        <p className="th-notes__none">No notes yet.</p>
      ) : (
        <ul className="th-notes__list">
          {notes.map((n) => (
            <li key={n.id}>
              <span className="th-notes__who">@{n.author}</span> {n.text}{" "}
              <span className="th-notes__when">{relative(n.created_at ?? "", now)}</span>
            </li>
          ))}
        </ul>
      )}
      {onAdd && (
        <form
          className="th-notes__form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!text.trim()) return;
            onAdd(card, text.trim());
            setText("");
          }}
        >
          <input
            className="th-notes__input"
            aria-label="Add a note for the team"
            placeholder="Add a note for the team"
            value={text}
            maxLength={500}
            onChange={(e) => setText(e.target.value)}
          />
          <button type="submit" className="th-action" disabled={!text.trim()}>
            Post
          </button>
        </form>
      )}
    </section>
  );
}
