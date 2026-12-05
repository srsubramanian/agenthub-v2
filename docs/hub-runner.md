# Hub runner: local actions from Team Hub

Status: design, planned as a later iteration (decided 2026-12-05). A small **local example** is
built and runs today (`services/runner`, `runner-skills/`, `/v1/runner/*`; see
[Try it on your machine](#try-it-on-your-machine)), with versioned, digest-pinned skills. The
production runner (SSO, signing, MDM packaging) is not built.

## Why

Some card actions only make sense on a person's laptop: run a Snowflake trace with their own login,
start Claude Code in the right repo, run a diagnostic script against a local checkout. The first
iteration covers the click-to-open cases with **deep links on cards** (`vscode://`, JetBrains,
`claude-cli://open?repo=…&q=…`). Deep links only go one way: the hub never learns what happened,
and someone has to be at the laptop to click.

The hub runner closes that gap. It is a small signed background program on each laptop that runs
allowlisted skills for the hub and reports the result back, so the result lands on the card and in
the audit log.

Alternatives considered and rejected: the canvas calling `localhost` (Chrome Local Network Access
prompts, CSRF and DNS-rebinding risk), a browser extension with native messaging (managed extension
plus a native host on every machine, works only while the browser is open). Claude Code channels
are worth revisiting once they leave research preview and support Bedrock.

## Goals and non-goals

Goals:

- Run a **named, versioned skill** with typed inputs on a specific person's laptop, at the hub's
  request, and return its output, exit status and metadata.
- Keep every run explainable: who asked, who approved, which skill version, what came back.
- Work behind corporate networks with no inbound connectivity to the laptop.

Non-goals:

- Arbitrary shell commands or free-form scripts sent from the hub. Never.
- Remote desktop, file browsing, or any long-lived control of the laptop.
- Replacing server-side reads. If a read-only service role can run a query in the hub, it runs in
  the hub. The runner is for actions that need the person's own credentials, tools or checkout.

## How it works

```text
 Hub API (FastAPI)                               Person's laptop
 ┌──────────────────────────┐  outbound WSS      ┌────────────────────────────┐
 │ /runner/ws               │◄──────────────────│ hub runner (signed daemon)  │
 │  - authenticates runner  │  actions in,       │  - SSO device login         │
 │  - routes RunRequest     │  results out       │  - local skill cache        │
 │  - records audit         │──────────────────►│  - confirm dialog           │
 └──────────────────────────┘                    │  - runs skill, sandboxed    │
           ▲                                      └────────────────────────────┘
           │ Review approved (state-changing skills only)
 LangGraph agent / person on a card
```

1. **Outbound only.** At login the runner signs in with company SSO (device-code flow) and opens
   one WebSocket to the hub API. It never listens on a port.
2. **Request.** A person clicks a card action, or an agent proposes one. The API sends a
   `RunRequest` to that person's runner.
3. **Verify.** The runner checks the skill name and version against its local cache of signed
   skills from the Skills registry, and validates inputs against the skill's input schema.
4. **Confirm.** The runner shows a native dialog: skill, version, inputs, who asked. Read-only
   skills may be marked "run without asking" by the person, per skill. State-changing skills always
   ask, and run only if the request carries an approved Review.
5. **Run.** The skill runs as the logged-in user with a timeout, an output size cap and a scrubbed
   environment.
6. **Report.** The runner sends a `RunResult` back. The API writes it to the card and calls
   `audit.record`.

## Protocol (sketch)

All messages are JSON over WSS, defined as Pydantic models in `teamhub_shared` so the API and any
Python tooling share them.

| Message | Direction | Key fields |
| --- | --- | --- |
| `RunnerHello` | runner → API | runner name, owner, runner version, skills held (name, version, digest) |
| `RunRequest` | API → runner | request id, thread id, skill pinned as name + version + digest, inputs, requested_by, review_id (later), expires_at |
| `RunAck` | runner → API | request id, `confirmed` / `declined` / `rejected` (with reason) |
| `RunOutcome` | runner → API | request id, skill (name, version, digest that ran), status, output (filtered, scalar only), duration |

Requests expire after a short window (for example 5 minutes) so a stale request never runs later.

## Skills the runner can run

Runner skills are ordinary entries in the Skills registry (SKILL.md format) with an extra manifest:

- `runner.entry`: the script inside the skill folder to run. No downloads at run time.
- `runner.inputs`: a JSON schema. Inputs are passed as arguments or environment variables, never
  spliced into a shell string.
- `runner.mode`: `read` or `change`. `change` requires an approved Review.
- `runner.needs`: declared local tools or credentials (for example `snowsql`, `claude`).

A skill version is immutable and signed when an owner approves it. The runner refuses an unsigned
skill or a digest mismatch.

## Versioning (skills and runner tasks)

Decided by subra 2026-12-05: skills and the tasks the hub sends to runners are versioned.

- **Each skill version is a folder** `runner-skills/<name>/<semver>/` with `skill.json` (name,
  version, mode, description, entry, inputs, outputs, timeout, `changes` since the last version)
  and its script. The loader refuses a manifest whose name or version disagrees with its folder.
- **Versions never change once published.** A fix is a new version. The **digest** (sha256 over
  every file's path and bytes) pins the exact contents.
- **Every task is pinned.** A `RunRequest` names `name@version` *and* the digest. A request with no
  version gets the registry's current default, and the hub writes the resolved version into the
  request, so a task never changes meaning after it is sent.
- **Runners report what they hold.** `RunnerHello` lists every version and digest on the machine.
  The hub refuses (409) to send a task the runner can't run exactly; the runner refuses a pinned
  version it doesn't have or whose local copy no longer matches the digest.
- **Results say what ran.** `RunOutcome` carries the skill ref; the hub drops (and audits as
  `runner.skill_mismatch`) a result whose version or digest differs from the one pinned. The card
  shows `name@version (digest)` and the audit log records skill and digest for request and result.
- **Registry policy** in `runner-skills/registry.json`: per skill, a `default` version and the list
  of `allowed` versions.
  - *Upgrade*: publish the new version folder, add it to `allowed`, then move `default` to it.
    Callers can try it first by pinning it explicitly.
  - *Rollback*: move `default` back. Nothing downloads, because runners keep every version.
  - *Withdraw*: remove a bad version from `allowed`; the hub refuses it (422) even when pinned.
- In production the folders come signed from the Skills registry and the policy lives in the hub
  database with an audit trail; the local example reads both from the repo.
- The **runner program** has its own version (`RunnerHello.version`), so the hub can refuse
  runners older than a minimum (later).

## Security model

- **Identity**: the runner holds a short-lived token from SSO, bound to the person. The API only
  routes a request to the runner of the person it is for.
- **Least power**: the worst a compromised hub can do is ask for an approved, signed skill, and the
  person still sees the confirmation dialog for anything not pre-allowed.
- **Two keys for changes**: `change` skills need a LangGraph Review with a named approver in the hub,
  then the person's local confirmation.
- **No sensitive data back**: the runner redacts outputs with the same rules as cards (no PAN, CVV,
  tokens, PII) before sending. The API redacts again before writing.
- **Audit**: request, acknowledgement and result are all recorded with `thread_id`, skill digest,
  requester and approver.
- **Kill switch**: an admin can disable a skill version or all runners from the hub. Runners check
  on connect and on every request.

## Rollout

- Built in Python and packaged as a single binary (decided 2026-12-05), code-signed for macOS and
  Windows, distributed through MDM, auto-updated.
- Pilot with the one team on the hub, read-only skills only.
- Track per skill: requests, confirmations, declines, failures, median time to result.

## Try it on your machine

A minimal, local version of the flow above: no SSO, no signing, a terminal prompt instead of a
native dialog, one read-only skill. Code: `services/runner/` (the runner),
`services/api/src/teamhub_api/routes/runner.py` (the hub side), `runner-skills/` (skills).

The skill is `repo-status`: it reads a git checkout and reports branch, commit and local changes.
Version `1.1.0` (the default) adds how far you are behind or ahead of `origin/main` as of your last
fetch; `1.0.0` stays available so you can see pinning and rollback. It never fetches or writes.

```bash
make install            # once
make api                # terminal 1: the hub on :8000 (in memory, no Docker needed)
make runner             # terminal 2: your runner, acting for priya.n, repo alias agenthub-v2=.
make web                # terminal 3 (optional): the canvas on :5173
make runner-ask         # terminal 4: ask for repo-status at the default version
```

Terminal 2 shows the request (skill, version, digest, inputs, who asked) and asks `Run it? [y/N]`.
Answer `y`: the result card appears on the canvas (Environments area) and in `GET /v1/cards`.
Answer `n`: a "didn't run" card appears instead. Then try:

- `make runner-ask-v1`: the same task pinned to 1.0.0; the card shows fewer rows and says which
  version ran.
- `make runner-skills`: every version with its digest, default and allowed flags.
- Edit `runner-skills/repo-status/1.1.0/run.py` while the runner is running, then ask again: the
  runner refuses because the local copy no longer matches the pinned digest. Undo the edit and
  restart both.
- Rollback: set `"default": "1.0.0"` in `runner-skills/registry.json`, restart the API, ask again.
- Withdraw: remove `"1.1.0"` from `allowed`, restart the API, `make runner-ask` gets a 422.
- Stop the runner and ask: the hub answers 409, nothing is queued.
- `make runner REPO=~/some/other/checkout` points the alias at another repo.

Every step is in the audit log: `runner.connected` (with versions held), `runner.request` (skill,
digest, whether the default was used), `runner.confirmed` / `runner.declined` / `runner.rejected`,
`runner.result` (skill, digest, status, duration).

What the example leaves out on purpose: SSO device login and per-person runner tokens (locally,
with `env=local` and no `TEAMHUB_RUNNER_TOKEN`, the runner is trusted to say who it acts for;
outside local a bearer token is required, and a production runner must get a token bound to the
person), signed bundles, `change` skills and Reviews, multi-instance routing (one API process holds
the connections), output redaction beyond "declared keys, scalar values only".

## Iteration slices

1. **Contract**: Pydantic messages, skill manifest fields, `/runner/ws` endpoint with a fake runner in
   tests. Card action `kind: runner_skill` alongside `deep_link`.
2. **Runner MVP**: SSO login, WebSocket client, skill cache, confirmation dialog, one read-only skill
   (for example the Snowflake trace), results back to the card.
3. **Hardening**: signing, sandbox limits, redaction, kill switch, MDM packaging, security review.
4. **Changes**: `change` skills behind Review interrupts.

## Use cases

- [Prod validation](prod-validation.md): the Playwright regression suite that can't run in AWS.

## Open decisions (do not assume)

- How the runner is packaged, and which MDM it ships through (language decided: Python).
- SSO provider and token lifetime for device login.
- Which skills come first, and whether the Snowflake trace runs locally at all or server-side.
- Who approves runner skills before they are signed.
- Whether "run without asking" is allowed in the regulated environment, and for which skills.
