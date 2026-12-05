import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { Area, CanvasSnapshot, Card, CardAction, Workstream } from "../api/types";
import { breakIns, changeBlockedBy, homeArea } from "../canvas/ownership";
import { layoutCanvas, rankCards, type AreaGroup, type Lens } from "../canvas/rank";
import { useNow } from "../hooks/useNow";
import { AreaTile, QuietRail } from "./AreaTile";
import { AreaRail, AreaView, Breadcrumb } from "./AreaView";
import { BriefingStrip, OnCall } from "./BriefingStrip";
import { TopBar } from "./TopBar";
import { DetailPanel, type PanelContent } from "./DetailPanel";

/**
 * The single-screen team canvas, with three levels of depth on the same screen:
 *
 * 1. Team canvas: every area as a tile (the most urgent card expanded in place), calm areas in a
 *    rail at the bottom.
 * 2. One area in full: its cards grouped by workstream; every other area shrinks to one line in a
 *    rail on the left, under anything that breaks in from outside. Owners open here.
 * 3. One card: the detail panel on the right, with the list still visible.
 *
 * The breadcrumb says where you are and takes you back up; Escape goes up one level.
 */
export function TeamCanvas({
  snapshot,
  user,
  onPin,
  onAddNote,
  onClaim,
  onRelease,
  initialLens = "team",
  footer,
  topBarExtra,
}: {
  snapshot: CanvasSnapshot;
  user: string;
  onPin?: (card: Card) => void;
  onAddNote?: (card: Card, text: string) => void;
  onClaim?: (ws: Workstream) => void;
  onRelease?: (ws: Workstream) => void;
  initialLens?: Lens;
  /** The chat bar, when the host wires editing. */
  footer?: ReactNode;
  /** Screen tabs and theme switch, when the host has them. */
  topBarExtra?: ReactNode;
}) {
  const now = useNow();
  const [lens, setLens] = useState<Lens>(initialLens);
  const [acknowledged, setAcknowledged] = useState<Set<string>>(() => new Set());
  const [panel, setPanel] = useState<PanelContent | null>(null);
  // Owners land on their own area; everyone else on the team canvas.
  const [areaId, setAreaId] = useState<Area | null>(() => homeArea(snapshot.areas, user));

  const layout = useMemo(
    () => layoutCanvas(snapshot.areas, snapshot.cards, { lens, user, acknowledged }),
    [snapshot, lens, user, acknowledged],
  );
  const groups = [...layout.active, ...layout.quiet];
  const columns = useMemo(() => toColumns(layout.active, layout.hero), [layout]);
  const openGroup = areaId ? (groups.find((g) => g.area.id === areaId) ?? null) : null;

  // Keep the open panel in step with live updates.
  const panelContent: PanelContent | null =
    panel?.kind === "card"
      ? { kind: "card", card: snapshot.cards.find((c) => c.id === panel.card.id) ?? panel.card }
      : panel;
  const panelCard = panelContent?.kind === "card" ? panelContent.card : null;

  const openCard = (card: Card) => setPanel({ kind: "card", card });
  const openArea = (area: Area) => {
    setAreaId(area);
    setPanel(null);
  };
  const toCanvas = () => {
    setAreaId(null);
    setPanel(null);
  };
  const onAction = (action: CardAction, card: Card) => {
    if (action === "pin") onPin?.(card);
    if (action === "acknowledge") setAcknowledged((prev) => new Set(prev).add(card.id ?? ""));
  };

  // Escape from an open area (with no card open) goes back to the team canvas.
  useEffect(() => {
    if (!openGroup || panel) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && toCanvas();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openGroup, panel]);

  const breaks = openGroup
    ? breakIns(snapshot.cards, snapshot.areas, openGroup.area.id, user, snapshot.break_in_urgency)
    : [];
  // A card opened from the rail belongs to another area: follow it there.
  const openFromRail = (card: Card) => {
    if (card.area) setAreaId(card.area);
    openCard(card);
  };

  const detail = panelContent && (
    <DetailPanel
      content={panelContent}
      now={now}
      onClose={() => setPanel(null)}
      onOpen={openCard}
      onAction={onAction}
      acknowledged={acknowledged}
      notes={snapshot.notes ?? []}
      onAddNote={onAddNote}
      blockedBy={panelCard ? changeBlockedBy(panelCard, snapshot.areas, user) : null}
    />
  );

  return (
    <div className="th-canvas" data-lens={lens} data-level={openGroup ? "area" : "canvas"}>
      <TopBar teamName={snapshot.team_name} lens={lens} onLens={setLens}>
        {topBarExtra}
      </TopBar>
      {openGroup ? (
        <div className="th-strip th-strip--crumbs">
          <Breadcrumb
            area={openGroup.area}
            card={panelCard}
            onCanvas={toCanvas}
            onArea={() => setPanel(null)}
          />
          <OnCall slots={snapshot.on_call} />
        </div>
      ) : (
        <BriefingStrip briefing={snapshot.briefing} onCall={snapshot.on_call} />
      )}
      {openGroup ? (
        <div className="th-canvas__main th-canvas__main--area">
          <AreaRail
            groups={groups.filter((g) => g.area.id !== openGroup.area.id)}
            breaks={breaks}
            onArea={openArea}
            onCard={openFromRail}
          />
          <AreaView
            key={openGroup.area.id}
            group={{
              ...openGroup,
              cards: rankCards(openGroup.cards, { lens, user, acknowledged }),
            }}
            user={user}
            lead={snapshot.lead}
            selectedId={panelCard?.id ?? null}
            onOpen={openCard}
            onClaim={onClaim}
            onRelease={onRelease}
          />
          {detail}
        </div>
      ) : (
        <div className="th-canvas__main">
          <div className="th-grid" aria-label="Team canvas">
            {columns.map((col, i) => (
              <div key={i} className="th-col">
                {i === 1 && layout.active.length === 0 && (
                  <p className="th-canvas__empty">All quiet.</p>
                )}
                {col.map((g) => (
                  <AreaTile
                    key={g.area.id}
                    group={g}
                    hero={layout.hero}
                    lens={lens}
                    user={user}
                    now={now}
                    onOpen={openCard}
                    onOpenArea={(group) => openArea(group.area.id)}
                  />
                ))}
                {i === 1 && (
                  <QuietRail groups={layout.quiet} onOpen={openCard} onOpenArea={openArea} />
                )}
              </div>
            ))}
          </div>
          {detail}
        </div>
      )}
      {footer}
    </div>
  );
}

/** Rough height of an area on the canvas, in card slots: the hero takes about three. */
const weight = (g: AreaGroup, hero: Card | null) =>
  (hero && g.cards.some((c) => c.id === hero.id) ? 3 : 0) + Math.min(g.cards.length, 2) + 0.5;

/**
 * Three columns, most urgent area in the middle. The rest go, in urgency order, to whichever column
 * is shortest so far (left before right before middle on a tie), so the screen stays balanced and
 * the hero keeps the centre. The quiet areas close the middle column.
 */
export function toColumns(active: AreaGroup[], hero: Card | null): AreaGroup[][] {
  const cols: AreaGroup[][] = [[], [], []];
  const height = [0, 0.5, 0];
  const heroGroup = hero ? active.find((g) => g.cards.some((c) => c.id === hero.id)) : undefined;
  if (heroGroup) {
    cols[1].push(heroGroup);
    height[1] += weight(heroGroup, hero);
  }
  for (const g of active) {
    if (g === heroGroup) continue;
    const order = [0, 2, 1];
    const i = order.reduce((best, c) => (height[c] < height[best] ? c : best), order[0]);
    cols[i].push(g);
    height[i] += weight(g, hero);
  }
  return cols;
}
