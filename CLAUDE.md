# Team Hub

Team Hub is one living canvas for application teams and their leadership. Ambient agents watch systems
of record (Jira, CI/CD, change tickets, test runs, alerts, Snowflake) and post cards, inbox items and
review requests. The canvas sorts cards by urgency, so it reshapes itself around what matters now.

Phase 1 pilot: Briefing and Release agents, read-only, team canvas and inbox.

**Scope today: one team.** Multi-team and leadership views may come later; they are not the current build.
Design every screen, agent and query for one team (`payments-core` in demo data). Keep `team` as a
parameter, but do not build cross-team or leadership views until asked.

## Project brief (binding)

@docs/team-hub-brief.md

The brief above is a copy of subra's Team Hub project brief. Its design principles and guardrails
bind every change here, together with the design guardrails below. Follow them strictly. If a task
would break one, stop and ask subra before writing code; never work around it. If the brief and
this file disagree, ask. Change the brief in its Doc first, then re-export it to `docs/`.

What is enforced: `tools/check_guardrails.py` checks the rules code can check (model calls only
through `teamhub_shared.llm`, no API/worker cross-imports, append-only history, theme colours only,
no random thread IDs, this file loads the brief). `make lint`, CI and a Claude Code Stop hook run
it. Everything else is checked by the `reviewer` agent and in PR review.

## Repo map

| Path | What lives there | Own CLAUDE.md |
| --- | --- | --- |
| `packages/shared/` | Pydantic models (Card, InboxItem, Review), connectors, audit helper, config | yes |
| `services/api/` | FastAPI: REST, WebSocket live updates, MCP server | yes |
| `services/agents/` | LangGraph agents + worker entrypoint, triggers, evals | yes |
| `services/runner/` | Hub runner local example: runs pinned, read-only skills on a laptop (`docs/hub-runner.md`) | yes |
| `runner-skills/` | Versioned runner skills (`<name>/<semver>/skill.json`) and `registry.json` (default, allowed) | yes |
| `web/` | React + TypeScript micro-frontend (Team canvas, My space, Brain, Skills) | yes |
| `migrations/` | SQL migrations for Aurora PostgreSQL | no, see `.claude/rules/migrations.md` |
| `infra/` | Deployment notes (ECS/Fargate, EventBridge, S3 artifacts) | no |
| `tools/playwright-reporter/` | Reporter the prod validation suite uses to post results | no, see its README |
| `docs/` | Design docs; `docs/README.md` says which are built and which are design only | no |

One Python codebase (uv workspace) runs as **two processes from one image**: the API service and the
agent worker. Do not import `teamhub_api` from `teamhub_agents` or the reverse; share through
`teamhub_shared`.

## Commands

```bash
make install        # uv sync (all packages and extras) + npm install
make dev-db         # local Postgres + OpenSearch (docker compose)
make api            # FastAPI on :8000
make worker         # run the Briefing agent once, locally
make listen         # worker in ambient mode: wakes agents on events (docs/event-layer.md)
make event E=build-failed  # fire a sample event at the API; make event-story, make incident-story
make mcp-pins       # what each MCP server offers now against the pins in the tool catalog
make test           # pytest across the workspace
make lint / fmt     # ruff (lint also runs the design guardrail checks)
make guardrails     # tools/check_guardrails.py on its own
make web / web-test # Vite dev server / vitest
make types          # regenerate TS types from the FastAPI OpenAPI schema
make runner         # hub runner example; then make runner-ask (see docs/hub-runner.md)
```

Run a single Python test: `uv run pytest services/api/tests/test_health.py -q`.

## Design guardrails (decided with subra; do not undo without asking)

Product decisions, each checked against the code on 2026-12-05. The scoped `CLAUDE.md` files say
how each one is enforced. If a task seems to need breaking one, stop and ask first.

**The screen**
- **One dense screen with drill-down, not an infinite or free-form canvas.** The page never
  scrolls; overflow stays inside columns and panels.
- **Four levels:** team canvas (area tiles) > one area in full (other areas shrink to a one-line
  rail) > card detail in a right side panel > link out to the source system. Escape goes up a level.
- **Owners land on their own area.** Ownership is per workstream inside an area. Anyone claims an
  unowned workstream at once; the team lead is told and can undo. Only the owner changes that
  workstream's cards on the team canvas; everyone else can read, ask, watch, add notes and keep
  private changes. Cards at or above `break_in_urgency` (85) break into every view.
- **Both dark and light themes, always**, from one shared set of `--th-*` CSS variables.

**Cards**
- **Cards are composed only from the fixed parts catalog** (`teamhub_shared.parts`) and validated
  by the server. No free-form HTML, no per-agent components. Data comes by reference to an approved
  query (`teamhub_shared.queries`), never inline SQL or URLs.
- **The card frame is fixed:** `why`, `urgency`, `thread_id`, `sources`, `owner`, `team`, `area`,
  expiry. Every card says why it is there and cites where its facts came from.
- **Rules decide, Claude words.** Urgency, kind, gates, sources and reviews come from code we can
  test. The model only rewords title, `why` and a summary; any failure keeps the rules' words.
  Where an agent's spec turns it on, an **investigate step** runs after the rules have decided:
  Claude picks from a short list of read-only lookups inside a budget and may add at most three
  cited findings, shown as a labelled hint. Findings never change what the rules decided.

**Changes by people (chat bar and click-and-ask)**
- **Edits start private:** preview > keep (only you see it) > share (team) > undo. Never apply a
  chat edit straight to the team canvas.
- **Chat cannot create cards** and cannot touch where a card came from (agent, thread, sources,
  owner, kind). It returns a short list of validated edit ops, nothing else.
- **A real-world action asked for in chat becomes a Review**, never a direct call.

**Agents**
- **Read-only.** Any state change is a Review for a **named human approver** through a LangGraph
  `interrupt()`, audited. **Agents never approve**, their own review or anyone else's. Executing an
  approved action belongs to a separate executor with its own permissions (not built).
- **Events** that wake agents are normalised to one `HubEvent` shape and handled idempotently (the
  same event twice wakes nobody twice); every wake is audited
  (`docs/event-layer.md`).

**Data**
- **Postgres is the source of truth and history is append-only.** Every card change is a new
  timestamped row in `card_versions`; everything that happens is a row in `canvas_events`. Never
  update or delete history; undo writes a newer version. Time travel is built on this.
- **OpenSearch is only an index**, rebuilt from Postgres. Nothing is stored only there.
- **Brain facts** (design only, `docs/brain-schema.md`): fixed envelope + versioned typed schemas +
  a free `note` type; reviewed by the owner; always cited.
- **Models: Bedrock in production.** The Anthropic API is for `TEAMHUB_ENV=local` only and is
  refused elsewhere. All model calls go through `teamhub_shared.llm`.

**Outside AWS**
- **Hub runner:** skills are versioned and digest-pinned, the runner connects outbound only, and
  the person confirms locally before anything runs. The hub sends a pinned skill reference, never
  a command.
- **Prod validation artifacts** live in S3 behind short-lived presigned URLs that the API signs
  with its ECS task role. The machine that runs the suite never holds AWS credentials.

## Global rules

- **Agents are read-only by default.** Anything that sends, posts, pages, holds a release or rolls
  back must be a Review (LangGraph `interrupt`) with a named approver. Card posting and reads are
  fine without review. See `.claude/rules/agent-safety.md`.
- **Audit everything an agent reads, concludes or proposes** via `teamhub_shared.audit.record`.
- **No sensitive data on cards or in the brain.** Never cardholder data (PAN, CVV), never credentials.
- **Every card says why it is there** (`why` field) and carries an `urgency` from 0 to 100.
- **Thread IDs are meaningful**: release ID, incident ID or change ticket, never random UUIDs.
- **Secrets come from the environment** (`${ENV}` in `.mcp.json`, `.env` locally). Never commit or
  read `.env` files; never hardcode tokens.
- **API contract first.** Change Pydantic models in `teamhub_shared`, then run `make types` so the
  web types follow. Never hand-edit `web/src/api/generated/`.
- Python 3.12, typed, formatted with ruff. TypeScript strict mode.
- Keep PRs small. Add or update tests with every behaviour change.
- **Docs travel with the code.** A change to behaviour, layout or a decision updates the nearest
  `CLAUDE.md`, the design doc's status line and `docs/README.md` in the same PR.
- `make test`, `make lint` and `make web-test` pass before a PR is opened. CI
  (`.github/workflows/ci.yml`) runs them on every PR, on Postgres too, and fails if `make types`
  would change the generated web types.

## Claude Code setup

- `.claude/settings.json`: permissions (allow tests/lint, deny secrets and generated code) and hooks.
- `.claude/rules/`: path-scoped guidance (python, api-contracts, agent-safety, frontend, migrations).
- `.claude/skills/`: `add-agent`, `add-card-type`, `release-checklist`.
- `.claude/agents/`: `reviewer`, `security-auditor`, `test-writer`.
- `.claude/hooks/`: `format.sh` after edits, `guard-secrets.sh` before shell commands,
  `check-guardrails.sh` before Claude finishes a turn (sends broken guardrails back to fix).

Settings are not inherited from parent folders: if you start Claude inside a subfolder, that folder
needs its own deny rules. Review changes to any `CLAUDE.md` in PRs and keep this file under 200 lines.

## Open decisions (do not assume)

The test result store and the on-call and paging tool, pilot teams, who approves a page, moving
approver role holders from the config file to a system such as ServiceNow groups, change-risk
scoring, Snowflake skills, the hub runner's packaging and MDM, whether a shared edit needs the card
owner's approval, how each system delivers events, artifact retention. Ask before baking any of
these into code; keep them behind config or connector interfaces. Each design doc ends with its own
open decisions.

Decided on 2026-12-05 (see the brief): the agent runtime is self-hosted LangGraph on ECS, woken by
EventBridge through SQS; the hub is a micro-frontend in the existing portal shell, which owns
sign-in and the theme; release holds go to the release manager, rollbacks to the affected team's
on-call lead and status-page updates to the incident lead (routing by review type is in
`teamhub_shared.approvers`; for now the role holders come from a config file); the hub runner is
packaged Python; tickets live in Jira, builds and deployments in Jenkins, change tickets in
ServiceNow, and alerts come from CloudWatch or Splunk; each area's lead owns and verifies that
area's facts in the brain, re-checked every 30 days.
