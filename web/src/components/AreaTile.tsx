import type { Card } from "../api/types";
import { concernsMe, type AreaGroup, type Lens } from "../canvas/rank";
import { CardView } from "./CardView";

/** How many cards fit in a normal area tile before the rest go behind "+N more". */
export const TILE_CARDS = 2;

export function AreaTile({
  group,
  hero,
  lens,
  user,
  now,
  onOpen,
  onOpenArea,
}: {
  group: AreaGroup;
  hero: Card | null;
  lens: Lens;
  user: string;
  now: number;
  onOpen: (card: Card) => void;
  onOpenArea: (group: AreaGroup) => void;
}) {
  const hasHero = hero !== null && group.cards.some((c) => c.id === hero.id);
  const others = group.cards.filter((c) => !hasHero || c.id !== hero.id);
  const shown = others.slice(0, hasHero ? 1 : TILE_CARDS);
  const hidden = others.length - shown.length;
  const dim = (c: Card) => lens === "me" && !concernsMe(c, user);
  return (
    <section className={`th-area${hasHero ? " th-area--hero" : ""}`} aria-label={group.area.label}>
      <h2 className="th-area__label">{group.area.label}</h2>
      <div className="th-area__cards">
        {hasHero && hero && (
          <CardView
            card={hero}
            size="hero"
            now={now}
            onOpen={onOpen}
            mine={concernsMe(hero, user)}
          />
        )}
        {shown.map((c) => (
          <CardView
            key={c.id}
            card={c}
            size="tile"
            now={now}
            onOpen={onOpen}
            dimmed={dim(c)}
            mine={concernsMe(c, user)}
            rich={!hasHero && shown.length === 1}
          />
        ))}
      </div>
      {hidden > 0 && (
        <button type="button" className="th-area__more" onClick={() => onOpenArea(group)}>
          +{hidden} more
        </button>
      )}
    </section>
  );
}

/** Calm areas sit at the edge as one line each. */
export function QuietRail({
  groups,
  onOpen,
}: {
  groups: AreaGroup[];
  onOpen: (card: Card) => void;
}) {
  if (groups.length === 0) return null;
  return (
    <section className="th-quiet" aria-label="Quiet areas">
      <h2 className="th-visually-hidden">Quiet areas</h2>
      <ul>
        {groups.map((g) => {
          const top = g.cards[0];
          return (
            <li key={g.area.id} className="th-quiet__item">
              <span className="th-quiet__label">{g.area.label}</span>{" "}
              {top ? (
                <button type="button" className="th-quiet__card" onClick={() => onOpen(top)}>
                  {top.title}
                </button>
              ) : (
                <span className="th-quiet__none">Nothing to report</span>
              )}
              {g.cards.length > 1 && <span className="th-quiet__count">+{g.cards.length - 1}</span>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
