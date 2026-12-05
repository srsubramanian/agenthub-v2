---
paths:
  - "services/api/**"
  - "packages/shared/src/teamhub_shared/models.py"
  - "web/src/api/**"
---
# API contract rules

- The FastAPI OpenAPI schema is the contract. Models live in `teamhub_shared.models`; routes declare
  `response_model` explicitly.
- After changing a model or route signature run `make types`; commit `web/openapi.json` and the
  regenerated `web/src/api/generated/` together with the backend change.
- Never hand-edit `web/src/api/generated/` (settings deny it).
- Additive changes only on `/v1`. Removing or renaming a field needs a new version or a deprecation
  window agreed with the web team.
- WebSocket messages use the `LiveEvent` envelope (`type`, `payload`, `at`). Add new `type` values,
  never change the meaning of an existing one.
- MCP tools exposed by the API are read-only unless they create a Review; never expose a tool that
  changes external state directly.
- No route creates a card from a chat request, applies a chat edit to the team canvas without the
  author's `share`, or records a review decision from anyone but the named approver.
- Routes marked "Internal:" have no caller check yet. Do not add new ones without one.
