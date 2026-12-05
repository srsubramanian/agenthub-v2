---
paths:
  - "web/**"
---
# Frontend rules

- React 19 + TypeScript strict, Vite, Vitest + Testing Library.
- This is a micro-frontend: export a `mount(el, props)` entry from `src/mount.tsx`; do not assume you
  own `document.body`, global CSS resets or the router. Prefix CSS classes with `th-`.
- API types come only from `src/api/generated/` (run `make types`); never write response types by hand.
- Live updates come over the WebSocket `LiveEvent` stream; do not poll.
- Canvas: sort by `urgency`, show at most one large card, always render the card's `why` line.
- One dense screen that never scrolls as a page. Drill down in place: team canvas > area > card
  detail panel > link to the source. No infinite or free-form canvas, no new routes for detail.
- Render card bodies only through `PartView` (catalog parts). No per-agent components and no raw
  HTML from card data.
- Edits are private first: Preview > Keep ("Only you see this") > Share > Undo. No "new card" UI.
- Dark and light themes both ship. Colours come only from `--th-*` variables in `canvas.css`,
  defined for both themes; check new UI in both.
- Accessibility: every interactive element is keyboard reachable and labelled. Motion respects
  `prefers-reduced-motion`.
- No secrets, tokens or cardholder data in the bundle, local storage or console logs.
