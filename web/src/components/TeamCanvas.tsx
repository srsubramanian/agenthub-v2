import { useMemo, useState, type ReactNode } from "react";
import type { CanvasSnapshot, Card, CardAction } from "../api/types";
import { layoutCanvas, type Lens } from "../canvas/rank";
import { useNow } from "../hooks/useNow";
import { AreaTile, QuietRail } from "./AreaTile";
import { BriefingStrip } from "./BriefingStrip";
import { DetailPanel, type PanelContent } from "./DetailPanel";

/**
 * The single-screen team canvas: briefing strip on top, loud areas as tiles (the most urgent card
 * expanded in place), calm areas in a rail at the edge, and a side panel for drill-down.
 */
export function TeamCanvas({
  snapshot,
  user,
  onPin,
  onAddNote,
  initialLens = "team",
  footer,
}: {
  snapshot: CanvasSnapshot;
  user: string;
  onPin?: (card: Card) => void;
  onAddNote?: (card: Card, text: string) => void;
  initialLens?: Lens;
  /** The chat bar, when the host wires editing. */
  footer?: ReactNode;
}) {
  const now = useNow();
  const [lens, setLens] = useState<Lens>(initialLens);
  const [acknowledged, setAcknowledged] = useState<Set<string>>(() => new Set());
  const [panel, setPanel] = useState<PanelContent | null>(null);

  const layout = useMemo(
    () => layoutCanvas(snapshot.areas, snapshot.cards, { lens, user, acknowledged }),
    [snapshot, lens, user, acknowledged],
  );

  // Keep the open panel in step with live updates.
  const panelContent: PanelContent | null =
    panel?.kind === "card"
      ? { kind: "card", card: snapshot.cards.find((c) => c.id === panel.card.id) ?? panel.card }
      : panel;

  const openCard = (card: Card) => setPanel({ kind: "card", card });
  const onAction = (action: CardAction, card: Card) => {
    if (action === "pin") onPin?.(card);
    if (action === "acknowledge") setAcknowledged((prev) => new Set(prev).add(card.id ?? ""));
  };

  return (
    <div className="th-canvas" data-lens={lens}>
      <BriefingStrip
        teamName={snapshot.team_name}
        briefing={snapshot.briefing}
        onCall={snapshot.on_call}
        lens={lens}
        onLens={setLens}
      />
      <div className="th-canvas__main">
        {layout.active.length === 0 ? (
          <p className="th-canvas__empty">All quiet.</p>
        ) : (
          <div className="th-grid" aria-label="Team canvas">
            {layout.active.map((g) => (
              <AreaTile
                key={g.area.id}
                group={g}
                hero={layout.hero}
                lens={lens}
                user={user}
                now={now}
                onOpen={openCard}
                onOpenArea={(group) => setPanel({ kind: "area", group })}
              />
            ))}
          </div>
        )}
        {panelContent && (
          <DetailPanel
            content={panelContent}
            now={now}
            onClose={() => setPanel(null)}
            onOpen={openCard}
            onAction={onAction}
            acknowledged={acknowledged}
            notes={snapshot.notes ?? []}
            onAddNote={onAddNote}
          />
        )}
      </div>
      <QuietRail groups={layout.quiet} onOpen={openCard} />
      {footer}
    </div>
  );
}
