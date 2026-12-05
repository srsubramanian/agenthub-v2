# web

The Team Hub React micro-frontend: Team canvas first (Phase 1), then My space, Brain and Skills.
It runs inside the existing portal shell; `index.html` + `src/dev.tsx` are only a standalone dev host.

## Layout

- `src/mount.tsx`: the micro-frontend contract: `mount(el, { team, user, apiBase })` returns an
  unmount function. The portal shell owns routing, auth and global styles.
- `src/App.tsx`: top-level surface switcher (lens: Me, My teams, Leadership).
- `src/components/Canvas.tsx`: sorts cards by urgency, renders one large card, the rest compact.
- `src/components/CardView.tsx`: maps `card.kind` to a renderer in `src/components/cards/`.
- `src/api/client.ts`: REST + WebSocket (`/v1/live`) client.
- `src/api/generated/`: types generated from the FastAPI OpenAPI schema. **Never edit by hand**;
  run `make types` from the repo root.

## Conventions

- React 19, TypeScript strict, function components and hooks; no global state library until needed.
- Types for API data come only from `src/api/types.ts`, which re-exports generated schema types.
- Live updates over the WebSocket; no polling.
- CSS classes prefixed `th-`; no global resets (we share the page with the portal shell).
- Always show a card's `why` line. At most one large card on the canvas.
- Accessibility: keyboard reachable, labelled controls; respect `prefers-reduced-motion`.

## Commands

`npm run dev` (proxies `/v1` to the API on :8000) · `npm test` · `npm run typecheck` · `npm run build`
