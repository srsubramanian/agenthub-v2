import { createContext, useContext } from "react";

/** Where the hub API lives, for links on cards (the portal shell may serve it elsewhere). */
export const ApiBaseContext = createContext("");

export const useApiBase = () => useContext(ApiBaseContext);

/** A source ref the browser can open: an https URL, or a hub path such as an artifact link. */
export function sourceHref(ref: string, apiBase: string): string | null {
  if (ref.startsWith("https://")) return ref;
  if (ref.startsWith("/v1/")) return `${apiBase}${ref}`;
  return null;
}
