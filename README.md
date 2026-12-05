# Team Hub

One living canvas for a team's daily work, kept alive by ambient agents. The goal is 13 application
teams and leadership; **today it is built for one team** on made-up demo data.
Python backend (one uv workspace, two processes: API + agent worker) and a React micro-frontend.

## Quick start

```bash
cp .env.example .env          # fill in what you need; never commit it
make install                  # uv sync (all extras) + npm install (needs uv, Python 3.12 and Node 22.22+)
make test && make web-test
make api                      # http://localhost:8000/docs, MCP at /mcp/
uv run python -m teamhub_agents.worker --agent briefing --team payments-core --post-to http://localhost:8000
make web                      # http://localhost:5173, canvas shows the posted cards live
make listen                   # ambient mode: the worker wakes agents on events
make event E=build-failed     # the release card turns red live; make event-story for more
```

See `CLAUDE.md` for the repo map, the design guardrails and Claude Code setup, and
[docs/README.md](docs/README.md) for what is built and what is still design.

## What works today (local, demo data)

- **Team canvas**: one dense screen for one team, with drill-down (canvas > area > card detail >
  source), workstream owners, dark and light themes, and a review inbox.
- **Chat bar and click-and-ask**: changes start as a private preview; keep, share and undo.
  History is append-only in Postgres (or in memory without a database).
- **Agents**: Briefing and Release, read-only. Events wake the Release agent (`make listen`, then
  `make event E=build-failed`); a release at risk drafts a hold for a named approver's inbox. Claude words the cards when a model is configured.
- **Prod validation**: a Playwright reporter posts runs; failures show as cards with artifacts in S3.
- **Hub runner (local example)**: `make runner`, then `make runner-ask`.

Not built: real connectors (waiting on the systems-of-record decision), the executor for approved
actions, the brain, time travel UI, SSO, deployment.

## Design notes

- [Event layer](docs/event-layer.md): how events wake agents (built locally; EventBridge + SQS in prod).
- [Claude locally](docs/claude-locally.md): run the chat bar and agents on Claude with `ant auth login` or your own API key.
- [Hub runner](docs/hub-runner.md): running allowlisted, versioned skills on a person's laptop (local example built).
- [Prod validation](docs/prod-validation.md): running the Playwright prod regression suite on a local machine (results and artifacts built).
- [Index and status of all design docs](docs/README.md)
- [Ambient agents roadmap](docs/ambient-agents.md): where the agents are and the order of next steps.
- [Brain schema](docs/brain-schema.md): how the hub remembers what people teach it (design only).
