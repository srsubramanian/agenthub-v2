import type { CanvasEdit, CanvasSnapshot } from "../api/types";

/** The snapshot as it would look with the pending preview applied (for the author only). */
export function withPreview(snapshot: CanvasSnapshot, edit: CanvasEdit | null): CanvasSnapshot {
  if (!edit || edit.status !== "preview" || !edit.preview?.length) return snapshot;
  const changed = new Map(edit.preview.map((c) => [c.id, c]));
  const cards = snapshot.cards
    .map((c) => (c.id && changed.has(c.id) ? changed.get(c.id)! : c))
    .filter((c) => !c.hidden);
  // A preview can also bring back a hidden card ("show all").
  for (const c of edit.preview) {
    if (!c.hidden && !snapshot.cards.some((s) => s.id === c.id)) cards.push(c);
  }
  return { ...snapshot, cards };
}
