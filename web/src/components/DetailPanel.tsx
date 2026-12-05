import { useEffect, useRef } from "react";
import type { Card, CardAction } from "../api/types";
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
}: {
  content: PanelContent;
  now: number;
  onClose: () => void;
  onOpen: (card: Card) => void;
  onAction: (action: CardAction, card: Card) => void;
  acknowledged: ReadonlySet<string>;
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
              const done =
                (a === "pin" && content.card.pinned) ||
                (a === "acknowledge" && acknowledged.has(content.card.id ?? ""));
              return (
                <button
                  key={a}
                  type="button"
                  className="th-action"
                  disabled={!WIRED.has(a) || done}
                  title={WIRED.has(a) ? undefined : "Coming in a later step"}
                  onClick={() => onAction(a, content.card)}
                >
                  {ACTION_LABELS[a]}
                </button>
              );
            })}
          </div>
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
