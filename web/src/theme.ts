import { useCallback, useState } from "react";

export type Theme = "dark" | "light";

const KEY = "teamhub-theme";

/** The person's saved theme, else what their system prefers. Storage may be missing or throw. */
export function initialTheme(): Theme {
  try {
    const saved = window.localStorage.getItem(KEY);
    if (saved === "dark" || saved === "light") return saved;
  } catch {
    // no storage: fall through to the system preference
  }
  const dark = window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  return dark ? "dark" : "light";
}

/** Theme state that remembers the choice in this browser. */
export function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, set] = useState<Theme>(initialTheme);
  const setTheme = useCallback((t: Theme) => {
    set(t);
    try {
      window.localStorage.setItem(KEY, t);
    } catch {
      // not remembered; the toggle still works for this visit
    }
  }, []);
  return [theme, setTheme];
}
