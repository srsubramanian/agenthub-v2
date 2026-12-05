import { createContext, useContext } from "react";
import type { Selection } from "../api/types";

/**
 * Click-and-ask wiring shared by every card on the canvas, so tiles and panels don't thread props.
 * The canvas works without a provider (read-only), which keeps existing tests and hosts simple.
 */
export interface Editing {
  /** What the open ask box is about, if one is open. */
  asking: Selection | null;
  startAsk: (selection: Selection) => void;
  cancelAsk: () => void;
  submitAsk: (request: string) => void;
  busy: boolean;
  /** Cards shown as they would look after the pending preview. */
  previewIds: ReadonlySet<string>;
  share: (editId: string) => void;
  discard: (editId: string) => void;
}

export const EditingContext = createContext<Editing | null>(null);

export function useEditing(): Editing | null {
  return useContext(EditingContext);
}

export const sameSelection = (a: Selection | null, b: Selection): boolean =>
  !!a && a.card_id === b.card_id && (a.part_index ?? null) === (b.part_index ?? null);
