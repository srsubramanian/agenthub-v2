// API types, re-exported from the generated OpenAPI schema. Run `make types` after backend changes.
import type { components } from "./generated/schema";

export type Card = components["schemas"]["Card"];
export type CardKind = components["schemas"]["CardKind"];
export type ReviewDecision = components["schemas"]["ReviewDecision"];

export interface LiveEvent {
  type: string;
  payload: Record<string, unknown>;
  at: string;
}
