# web

The Team Hub React micro-frontend: Team canvas first (Phase 1), then My space, Brain and Skills.
It runs inside the existing portal shell; `index.html` + `src/dev.tsx` are only a standalone dev host.

## Layout

- `src/mount.tsx`: the micro-frontend contract: `mount(el, { team, user, apiBase })` returns an
  unmount function. The portal shell owns routing, auth and global styles.
- `src/App.tsx`: loads the team's canvas snapshot and the person's inbox, re-reads them on live
  events, and switches between the two screens (Canvas, Inbox) and the theme.
- `src/theme.ts` + `.th-app[data-theme]` in `canvas.css`: dark and light themes share one set of
  `--th-*` colour variables. The header toggle saves the choice in localStorage; default follows
  `prefers-color-scheme`. Never hardcode a colour in a component rule: add or reuse a variable.
- `src/components/TopBar.tsx`: header (wordmark, lens, team) and `HubNav` (screens, inbox count,
  Dark/Light toggle).
- `src/components/InboxView.tsx`: the review inbox. Reviews show the draft and what would happen;
  only the named approver sees Approve / Reject (`decideReview`). No edit-the-draft yet.
- `src/components/TeamCanvas.tsx`: the single non-scrolling screen: `BriefingStrip` (headline,
  on-call), area groups in three columns (`toColumns`: the hero's area in the middle), the quiet
  panel for calm areas, and the
  drill-down `DetailPanel`. Three depth levels on one screen: team canvas; one area in full
  (`AreaView`: cards by workstream, other areas in the left `AreaRail`, `Breadcrumb` on top); one
  card in the `DetailPanel` on the right. Owners land on their own area. Escape goes up a level.
- `src/canvas/ownership.ts`: workstream helpers (home area, who may change a card, break-ins: cards
  at or above `break_in_urgency` for everyone, plus work that touches what you own).
- `src/canvas/rank.ts`: ranking and layout. The lens changes ranking, never the data.
- `src/components/CardView.tsx`: the fixed card frame in three sizes (hero, tile, detail).
- `src/components/parts/PartView.tsx`: one renderer per catalog part, plus tile summaries.
- `src/canvas.css`: all styles, `th-` prefixed, scoped under `.th-app`.
- `src/api/client.ts`: REST + WebSocket (`/v1/live`) client.
- Editing: `src/components/ChatBar.tsx` (ask about the whole canvas; Keep / Share / Undo; your
  private changes), `AskBox.tsx` (the prompt beside a clicked card or part), `src/editing/`
  (`EditingContext` so cards can open an ask box without prop drilling; `withPreview`). Previews and
  kept edits are tagged "Preview" / "Only you see this". Notes live in the detail panel.
- `src/api/generated/`: types generated from the FastAPI OpenAPI schema. **Never edit by hand**;
  run `make types` from the repo root.

## Conventions

- React 19, TypeScript strict, function components and hooks; no global state library until needed.
- Types for API data come only from `src/api/types.ts`, which re-exports generated schema types.
- Live updates over the WebSocket; no polling.
- CSS classes prefixed `th-`; no global resets (we share the page with the portal shell).
- Always show a card's `why` line. At most one expanded (hero) card on the canvas.
- New visual building blocks are catalog parts (backend first, then `PartView`), not per-kind
  components. Unknown parts render their `fallback` text.
- Accessibility: keyboard reachable, labelled controls; respect `prefers-reduced-motion`.

## Commands

`npm run dev` (proxies `/v1` to the API on :8000) · `npm test` · `npm run typecheck` · `npm run build`

## Design guardrails for the web app (do not weaken)

- **One dense screen.** The page never scrolls; only columns and panels scroll inside themselves.
  Do not add routes, tabs, modals or a free-form/infinite canvas for things that fit the drill-down.
- **Four levels, in place:** team canvas (area tiles) > one area in full (`AreaView`, other areas
  in the one-line `AreaRail`) > card detail in the right `DetailPanel` (the list stays visible) >
  link out to the source. `Breadcrumb` on top, Escape goes up one level.
- **Owners land on their own area**; everyone else lands on the team canvas. Cards at or above
  `break_in_urgency` and work that touches what you own break into your view.
- **Cards render only catalog parts** through `PartView`. No per-agent or per-kind card
  components, no `dangerouslySetInnerHTML`, nothing rendered from `card.body`. Unknown parts show
  their `fallback` text.
- **Every card shows its `why` at every size.** Sources (as links out) and the owner show on the
  hero and in the detail panel. Never drop them from the frame to save space.
- **Edits are private first.** Show a preview, then Keep ("Only you see this"), then Share, with
  Undo after sharing. The UI must never share on the person's behalf, and has no "new card" flow.
- **Approve / Reject appear only for the named approver.** The server checks again; the UI check is
  for clarity, not security.
- **Both themes, always.** Every colour is a `--th-*` variable defined for dark and light in
  `canvas.css`. Check every new screen or state in both themes before you call it done.
- **Colour is for problems.** Calm states stay neutral; tone comes from the part's `tone`/`status`,
  and is never the only signal (pair it with text or an icon).
- **Server decides, the web shows.** No urgency scoring, ownership rules or validation that exists
  only in the browser.

Not built yet (in the mockups, do not assume they exist): History / time travel, search, hand
off / set backup / reassign, "Since you last looked", edit-the-draft in the inbox, My space, Brain
and Skills screens.
