// API types, re-exported from the generated OpenAPI schema. Run `make types` after backend changes.
import type { components } from "./generated/schema";

type S = components["schemas"];

export type Card = S["Card"];
export type Source = S["Source"];
export type CardKind = S["CardKind"];
export type CardAction = S["CardAction"];
export type Area = S["Area"];
export type AreaInfo = S["AreaInfo"];
export type Workstream = S["Workstream"];
export type Briefing = S["Briefing"];
export type OnCallSlot = S["OnCallSlot"];
export type CanvasSnapshot = S["CanvasSnapshot"];
export type ReviewDecision = S["ReviewDecision"];
export type CanvasEdit = S["CanvasEdit"];
export type EditStatus = S["EditStatus"];
export type Selection = S["Selection"];
export type CardNote = S["CardNote"];
export type CardVersion = S["CardVersion"];
export type InboxItem = S["InboxItem"];
export type InboxKind = S["InboxKind"];
export type DecisionAccepted = S["DecisionAccepted"];
export type Part = NonNullable<Card["parts"]>[number];
export type PartType = Part["type"];
export type Tone = S["Tone"];
export type Status = S["Status"];

export interface LiveEvent {
  type: string;
  payload: Record<string, unknown>;
  at: string;
}
