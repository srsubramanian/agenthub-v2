import type { ReactNode } from "react";
import type { Lens } from "../canvas/rank";
import type { Theme } from "../theme";

/**
 * The header row on every screen: wordmark, lens (Me / My team) when the screen has one, team name,
 * and whatever the host adds on the right (screen tabs, theme switch).
 */
export function TopBar({
  teamName,
  lens,
  onLens,
  children,
}: {
  teamName: string;
  lens?: Lens;
  onLens?: (lens: Lens) => void;
  children?: ReactNode;
}) {
  return (
    <header className="th-top">
      <div className="th-top__left">
        <span className="th-wordmark">Team Hub</span>
        {lens && onLens && (
          <div className="th-lens" role="group" aria-label="Lens">
            {(
              [
                ["me", "Me"],
                ["team", "My team"],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                className="th-lens__option"
                aria-pressed={lens === value}
                onClick={() => onLens(value)}
              >
                {label}
              </button>
            ))}
          </div>
        )}
        <span className="th-top__team">{teamName}</span>
      </div>
      {children && <div className="th-top__right">{children}</div>}
    </header>
  );
}

export type View = "canvas" | "inbox";

/** Screen tabs and the theme switch, shown on the right of the top bar. */
export function HubNav({
  view,
  onView,
  inboxCount,
  theme,
  onTheme,
}: {
  view: View;
  onView: (v: View) => void;
  inboxCount: number;
  theme: Theme;
  onTheme: (t: Theme) => void;
}) {
  return (
    <>
      <nav className="th-tabs" aria-label="Screens">
        <button
          type="button"
          className="th-tabs__tab"
          aria-current={view === "canvas" ? "page" : undefined}
          onClick={() => onView("canvas")}
        >
          Canvas
        </button>
        <button
          type="button"
          className="th-tabs__tab"
          aria-current={view === "inbox" ? "page" : undefined}
          onClick={() => onView("inbox")}
        >
          Inbox
          {inboxCount > 0 && (
            <span className="th-tabs__count" aria-label={`${inboxCount} open`}>
              {inboxCount}
            </span>
          )}
        </button>
      </nav>
      <div className="th-theme" role="group" aria-label="Theme">
        {(["dark", "light"] as const).map((t) => (
          <button
            key={t}
            type="button"
            className="th-theme__option"
            aria-pressed={theme === t}
            onClick={() => onTheme(t)}
          >
            {t === "dark" ? "Dark" : "Light"}
          </button>
        ))}
      </div>
    </>
  );
}
