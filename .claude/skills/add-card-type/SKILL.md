---
name: add-card-type
description: Add a new card kind end to end (shared model, API, generated TS types, React renderer, tests). Use when a new kind of canvas card is needed.
---
# Add a card type

Most new cards need no new type: agents compose the body from the parts catalog
(`teamhub_shared/parts.py`). Add a card kind only when the canvas must treat it differently
(sorting, strip, lifecycle). Add a new *part* when agents need a visual the catalog lacks: model in
`parts.py` (add it to `Part` and `PART_TYPES`), `make types`, a renderer case in
`web/src/components/parts/PartView.tsx`, tests on both sides.

1. **Model.** Add the value to `CardKind` in `packages/shared/src/teamhub_shared/models.py`. If it needs
   structured fields, add a `<Name>Body` Pydantic model and document it. No sensitive data fields.
2. **Producer.** Make the agent that emits it set `kind`, `why` and `urgency` (see
   `.claude/rules/agent-safety.md`).
3. **Contract.** Run `make types` and commit `web/openapi.json` and `web/src/api/generated/`.
4. **Renderer.** Cards render through the fixed frame in `web/src/components/CardView.tsx`; a kind
   only needs web changes if the canvas treats it differently (see `src/canvas/rank.ts`). Always show
   the `why` line.
5. **Tests.** Backend: model validation test in `packages/shared/tests/`. Frontend: a Vitest render test.
6. Check the canvas still shows at most one expanded (hero) card, still fits one screen without
   page scroll, and that the new kind or part looks right in both the dark and the light theme.
