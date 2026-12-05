---
name: add-card-type
description: Add a new card kind end to end (shared model, API, generated TS types, React renderer, tests). Use when a new kind of canvas card is needed.
---
# Add a card type

1. **Model.** Add the value to `CardKind` in `packages/shared/src/teamhub_shared/models.py`. If it needs
   structured fields, add a `<Name>Body` Pydantic model and document it. No sensitive data fields.
2. **Producer.** Make the agent that emits it set `kind`, `why` and `urgency` (see
   `.claude/rules/agent-safety.md`).
3. **Contract.** Run `make types` and commit `web/openapi.json` and `web/src/api/generated/`.
4. **Renderer.** Add a component in `web/src/components/cards/` and map the kind in
   `web/src/components/CardView.tsx`. It must show the `why` line and degrade gracefully when the
   body is missing fields.
5. **Tests.** Backend: model validation test in `packages/shared/tests/`. Frontend: a Vitest render test.
6. Check the canvas still shows at most one large card.
