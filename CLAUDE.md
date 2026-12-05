# Team Hub

Team Hub is one living canvas for 13 application teams and leadership. Ambient agents watch systems
of record (Jira, CI/CD, change tickets, test runs, alerts, Snowflake) and post cards, inbox items and
review requests. The canvas sorts cards by urgency, so it reshapes itself around what matters now.

Phase 1 pilot: Briefing and Release agents, read-only, 2 or 3 teams, team canvas and inbox.

## Repo map

| Path | What lives there | Own CLAUDE.md |
| --- | --- | --- |
| `packages/shared/` | Pydantic models (Card, InboxItem, Review), connectors, audit helper, config | yes |
| `services/api/` | FastAPI: REST, WebSocket live updates, MCP server | yes |
| `services/agents/` | LangGraph agents + worker entrypoint, triggers, evals | yes |
| `services/runner/` | Hub runner local example: runs pinned, read-only skills on a laptop (`docs/hub-runner.md`) | no |
| `runner-skills/` | Versioned runner skills (`<name>/<semver>/skill.json`) and `registry.json` (default, allowed) | no |
| `web/` | React + TypeScript micro-frontend (Team canvas, My space, Brain, Skills) | yes |
| `migrations/` | SQL migrations for Aurora PostgreSQL | no, see `.claude/rules/migrations.md` |
| `infra/` | Deployment notes (ECS/Fargate, EventBridge, S3 artifacts) | no |
| `tools/playwright-reporter/` | Reporter the prod validation suite uses to post results | no |

One Python codebase (uv workspace) runs as **two processes from one image**: the API service and the
agent worker. Do not import `teamhub_api` from `teamhub_agents` or the reverse; share through
`teamhub_shared`.

## Commands

```bash
make install        # uv sync + npm install
make dev-db         # local Postgres + OpenSearch (docker compose)
make api            # FastAPI on :8000
make worker         # run the Briefing agent once, locally
make listen         # worker in ambient mode: wakes agents on events (docs/event-layer.md)
make event E=build-failed  # fire a sample event at the API; make event-story for a sequence
make test           # pytest across the workspace
make lint / fmt     # ruff
make web / web-test # Vite dev server / vitest
make types          # regenerate TS types from the FastAPI OpenAPI schema
make runner         # hub runner example; then make runner-ask (see docs/hub-runner.md)
```

Run a single Python test: `uv run pytest services/api/tests/test_health.py -q`.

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

## Claude Code setup

- `.claude/settings.json`: permissions (allow tests/lint, deny secrets and generated code) and hooks.
- `.claude/rules/`: path-scoped guidance (python, api-contracts, agent-safety, frontend, migrations).
- `.claude/skills/`: `add-agent`, `add-card-type`, `release-checklist`.
- `.claude/agents/`: `reviewer`, `security-auditor`, `test-writer`.
- `.claude/hooks/`: `format.sh` after edits, `guard-secrets.sh` before shell commands.

Settings are not inherited from parent folders: if you start Claude inside a subfolder, that folder
needs its own deny rules. Review changes to any `CLAUDE.md` in PRs and keep this file under 200 lines.

## Open decisions (do not assume)

Systems of record, pilot teams, agent runtime (self-hosted LangGraph vs LangSmith Agent Server),
portal shell vs standalone, approvers per review type, brain owners, change-risk scoring, Snowflake
skills. Ask before baking any of these into code; keep them behind config or connector interfaces.
