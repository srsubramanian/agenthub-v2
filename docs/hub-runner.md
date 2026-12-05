# Hub runner: local actions from Team Hub

Status: design, planned as a later iteration (decided 2026-12-05). No code yet.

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
| `RunnerHello` | runner → API | runner id, runner version, OS, skills cached (name@version) |
| `RunRequest` | API → runner | request id, thread id, skill, version, inputs, requested_by, review_id (if any), expires_at |
| `RunAck` | runner → API | request id, `confirmed` / `declined` / `rejected` (with reason) |
| `RunResult` | runner → API | request id, exit status, output (redacted, capped), duration, skill digest |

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

- Built as a single binary (language open: Go or packaged Python), code-signed for macOS and
  Windows, distributed through MDM, auto-updated.
- Pilot with the one team on the hub, read-only skills only.
- Track per skill: requests, confirmations, declines, failures, median time to result.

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

- Runner language and packaging, and which MDM it ships through.
- SSO provider and token lifetime for device login.
- Which skills come first, and whether the Snowflake trace runs locally at all or server-side.
- Who approves runner skills before they are signed.
- Whether "run without asking" is allowed in the regulated environment, and for which skills.
