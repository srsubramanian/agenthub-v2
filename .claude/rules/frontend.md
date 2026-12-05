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
- Accessibility: every interactive element is keyboard reachable and labelled. Motion respects
  `prefers-reduced-motion`.
- No secrets, tokens or cardholder data in the bundle, local storage or console logs.
