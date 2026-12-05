# Team Hub

One living canvas for 13 application teams and leadership, kept alive by ambient agents.
Python backend (one uv workspace, two processes: API + agent worker) and a React micro-frontend.

## Quick start

```bash
cp .env.example .env          # fill in what you need; never commit it
make install                  # uv sync + npm install (needs uv, Python 3.12 and Node 22.22+)
make test && make web-test
make api                      # http://localhost:8000/docs, MCP at /mcp/
uv run python -m teamhub_agents.worker --agent briefing --team payments-core --post-to http://localhost:8000
make web                      # http://localhost:5173, canvas shows the posted cards live
make listen                   # ambient mode: the worker wakes agents on events
make event E=build-failed     # the release card turns red live; make event-story for more
```

See `CLAUDE.md` for the repo map, rules and Claude Code setup. Status: skeleton. Phase 1 (Briefing
and Release agents, read-only) builds on this; real connectors wait on the systems-of-record decision.

## Design notes

- [Event layer](docs/event-layer.md): how events wake agents (built locally; EventBridge + SQS in prod).
- [Claude locally](docs/claude-locally.md): run the chat bar and agents on Claude with `ant auth login` or your own API key.
- [Hub runner](docs/hub-runner.md): running allowlisted skills on a person's laptop (planned iteration).
- [Prod validation](docs/prod-validation.md): running the Playwright prod regression suite on a local machine.
