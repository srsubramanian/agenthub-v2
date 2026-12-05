import { useState } from "react";
import type { Area, AreaInfo, Card, Workstream } from "../api/types";
import type { AreaGroup } from "../canvas/rank";
import { cardWorkstream, toneOf, type BreakIn } from "../canvas/ownership";

/** Where you are: Team canvas / area / card. Each step but the last takes you back up. */
export function Breadcrumb({
  area,
  card,
  onCanvas,
  onArea,
}: {
  area: AreaInfo | null;
  card: Card | null;
  onCanvas: () => void;
  onArea: () => void;
}) {
  return (
    <nav className="th-crumbs" aria-label="Where you are">
      <ol>
        <li>
          {area ? (
            <button type="button" className="th-crumbs__link" onClick={onCanvas}>
              Team canvas
            </button>
          ) : (
            <span aria-current="page">Team canvas</span>
          )}
        </li>
        {area && (
          <li>
            {card ? (
              <button type="button" className="th-crumbs__link" onClick={onArea}>
                {area.label}
              </button>
            ) : (
              <span aria-current="page">{area.label}</span>
            )}
          </li>
        )}
        {area && card && (
          <li>
            <span aria-current="page">{card.thread_id}</span>
          </li>
        )}
      </ol>
    </nav>
  );
}

/** Level 2, left: what breaks in from outside the area, then every other area as one line. */
export function AreaRail({
  groups,
  breaks,
  onArea,
  onCard,
}: {
  groups: AreaGroup[];
  breaks: BreakIn[];
  onArea: (area: Area) => void;
  onCard: (card: Card) => void;
}) {
  return (
    <nav className="th-rail" aria-label="Other areas">
      {breaks.length > 0 && (
        <section className="th-rail__breaks" aria-label="Needs you">
          <h2 className="th-rail__heading">
            Breaking in <span className="th-rail__count">{breaks.length} items</span>
          </h2>
          {breaks.map(({ card, reason }) => (
            <button
              key={card.id}
              type="button"
              className={`th-rail__break th-rail__break--${reason}`}
              onClick={() => onCard(card)}
            >
              <span className="th-card__bar" aria-hidden="true">
                <span
                  className={`th-card__fill th-card__fill--${toneOf(card.urgency)}`}
                  style={{ width: `${card.urgency}%` }}
                />
              </span>
              <span className="th-rail__kind">
                {reason === "team" ? `Team-wide · urgency ${card.urgency}` : "Touches your work"}
              </span>
              <span className="th-rail__title">{card.title}</span>
              <span className="th-rail__why">{card.why}</span>
            </button>
          ))}
        </section>
      )}
      <h2 className="th-rail__heading">
        Rest of the team <span className="th-rail__count">{groups.length} areas</span>
      </h2>
      <ul className="th-rail__areas">
        {groups.map((g) => {
          const top = g.cards[0];
          return (
            <li key={g.area.id}>
              <button type="button" className="th-rail__area" onClick={() => onArea(g.area.id)}>
                <span
                  className={`th-dot th-dot--${top ? toneOf(top.urgency) : "ok"}`}
                  aria-hidden="true"
                />
                <span className="th-rail__label">{g.area.label}</span>
                <span className="th-rail__line">{top ? top.title : "Nothing to report"}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

const ownerLine = (area: AreaInfo) => {
  const owned = (area.workstreams ?? []).filter((w) => w.owner);
  if (owned.length === 0) return "No owner yet";
  return owned.map((w) => `${w.owner} (${w.label})`).join(", ");
};

/**
 * Level 2: one area in full. Cards grouped by workstream. Your own workstreams are open; when you
 * own one here, the others in the area start folded. Anyone can claim an unowned workstream.
 */
export function AreaView({
  group,
  user,
  lead,
  selectedId,
  onOpen,
  onClaim,
  onRelease,
}: {
  group: AreaGroup;
  user: string;
  lead?: string | null;
  selectedId: string | null;
  onOpen: (card: Card) => void;
  onClaim?: (ws: Workstream) => void;
  onRelease?: (ws: Workstream) => void;
}) {
  const { area, cards } = group;
  const workstreams = area.workstreams ?? [];
  const ownsHere = workstreams.some((w) => w.owner === user);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [claimed, setClaimed] = useState<string | null>(null);
  const byWs = (ws: Workstream) => cards.filter((c) => cardWorkstream(c, [area])?.id === ws.id);
  const top = cards[0];

  return (
    <section className="th-areaview" aria-labelledby="th-areaview-title">
      <header className="th-areaview__head">
        <p className="th-areaview__tag">{ownsHere ? "Your area" : "Area"}</p>
        <h2 id="th-areaview-title" className="th-areaview__title" tabIndex={-1}>
          {area.label}
        </h2>
        <p className="th-areaview__summary">
          {top ? `${top.title}. ${top.why}.` : "Nothing to report."}
        </p>
        <p className="th-areaview__owners">
          Owners: {ownerLine(area)}
          {workstreams.find((w) => w.backup)?.backup
            ? ` · Backup: ${workstreams.find((w) => w.backup)?.backup}`
            : ""}
        </p>
      </header>
      {workstreams.map((ws) => {
        const list = byWs(ws);
        const mine = ws.owner === user;
        const isOpen = open[ws.id] ?? (mine || !ownsHere);
        return (
          <section key={ws.id} className="th-ws" aria-label={ws.label}>
            <div className="th-ws__head">
              <button
                type="button"
                className="th-ws__toggle"
                aria-expanded={isOpen}
                onClick={() => setOpen((o) => ({ ...o, [ws.id]: !isOpen }))}
              >
                <span className="th-ws__label">{ws.label}</span>
                <span className="th-ws__meta">
                  {ws.owner ? `Owner ${ws.owner}` : "No owner"} · {list.length}{" "}
                  {list.length === 1 ? "item" : "items"}
                </span>
              </button>
              {mine && <span className="th-tag th-tag--mine">Yours</span>}
              {!ws.owner && onClaim && user !== "anonymous" && (
                <button
                  type="button"
                  className="th-action"
                  onClick={() => {
                    setClaimed(ws.id);
                    onClaim(ws);
                  }}
                >
                  Claim {ws.label}
                </button>
              )}
            </div>
            {claimed === ws.id && mine && (
              <p className="th-ws__claimed" role="status">
                You own {ws.label} now.{" "}
                {lead ? `${lead} (team lead) was told and can undo it.` : ""}{" "}
                {onRelease && (
                  <button
                    type="button"
                    className="th-crumbs__link"
                    onClick={() => {
                      setClaimed(null);
                      onRelease(ws);
                    }}
                  >
                    Undo
                  </button>
                )}
              </p>
            )}
            {isOpen &&
              (list.length === 0 ? (
                <p className="th-ws__none">Nothing to report.</p>
              ) : (
                <ul className="th-ws__rows">
                  {list.map((c) => (
                    <li key={c.id}>
                      <button
                        type="button"
                        className={`th-row th-row--${toneOf(c.urgency)}`}
                        aria-current={c.id === selectedId ? "true" : undefined}
                        onClick={() => onOpen(c)}
                      >
                        <span className="th-card__bar" aria-hidden="true">
                          <span
                            className={`th-card__fill th-card__fill--${toneOf(c.urgency)}`}
                            style={{ width: `${c.urgency}%` }}
                          />
                        </span>
                        <span className="th-row__id">{c.thread_id}</span>
                        <span className="th-row__main">
                          <span className="th-row__title">{c.title}</span>
                          <span className="th-row__why">{c.why}</span>
                        </span>
                        <span className="th-row__who">{c.owner ? `@${c.owner}` : ""}</span>
                        <span className="th-row__score" aria-label={`Urgency ${c.urgency}`}>
                          {c.urgency}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              ))}
          </section>
        );
      })}
    </section>
  );
}
