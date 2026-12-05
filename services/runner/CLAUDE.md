# services/runner

The hub runner: a small program on a person's laptop that runs allowlisted skills when that person
asks from the hub. This is a **local example** (`make runner`, then `make runner-ask`); the signed
production runner is not built. Design: `docs/hub-runner.md`.

## Layout

- `src/teamhub_runner/core.py`: what happens to one request. No network, so it is easy to test.
- `src/teamhub_runner/__main__.py`: the CLI: connects **out** to `/v1/runner/ws`, says hello with
  the skill versions on disk, asks the person in the terminal, sends the ack and the result.
- Skill bundles and the registry come from `teamhub_shared.runner` and `runner-skills/`.

## Design guardrails (do not weaken)

- **Outbound only.** The runner opens one WebSocket to the hub. Nothing listens on the laptop: no
  local HTTP server, no localhost port, no browser extension.
- **Skills, never commands.** A request names `name@version` + digest. The runner runs only a skill
  folder it already holds whose digest still matches, with fixed arguments, no shell, a timeout and
  a minimal environment. Never add "run this string" or let inputs become arguments unchecked.
- **The person confirms locally** before a skill runs, in the runner's own window. A person may
  pre-allow a named skill when starting their runner; the hub can never switch confirmation off.
- **Only for its owner.** A runner acts on requests from the person it belongs to and no one else.
- **Read-only skills only** for now (`mode: "read"`). `change` skills need a Review first and are
  not built.
- **The hub sees little.** Repos are aliases, not paths. Output is the manifest's declared keys
  with short scalar values, scrubbed; never raw logs.
- **Everything is audited** on the hub side: connect, request, confirm or decline, result, and any
  version or digest mismatch.

Test: `uv run pytest services/runner -q`
