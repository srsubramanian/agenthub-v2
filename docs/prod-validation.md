# Prod validation: a Playwright regression suite run on a local machine

Status: design, no code yet (2026-12-05). Builds on [hub-runner.md](hub-runner.md).

## Problem

The team has a Playwright regression suite that validates production after a release and on a
schedule. It cannot run in the team's AWS account, so it has to run on a machine the team controls:
a person's laptop or a dedicated desk machine. The hub should be able to start a run, know whether
it happened, and show the result on the canvas with screenshots and traces, with the same audit
trail as everything else.

## Recommendation in one paragraph

Package the suite as a **runner skill** (`prod-validation`) and run it through the hub runner. Start
runs from a card button, from the Release agent after a deploy window, or from a hub schedule. Send
each request to a **pool** of opted-in runners, and make one of them an always-on **dedicated
machine** so scheduled runs don't depend on someone's laptop being awake. Fetch test-account
secrets on the machine at run time, never from the hub. Return a summary to the card and upload
screenshots and traces as run artifacts. If the runner isn't built yet, a plain scheduled job that
posts results to the hub is a workable stopgap (see the end of this doc).

## How a run flows

```text
 trigger (card button / Release agent / schedule)
        │
        ▼
 Hub API: create ValidationRun(thread_id = release id or "prod-validation:<date>")
        │  queue with TTL, pick a runner from the pool
        ▼
 hub runner on machine ──► confirm (laptop) or auto-run (dedicated machine, pre-approved)
        │  verify suite version + digest, fetch secrets, run npx playwright test
        ▼
 RunResult (summary JSON)  +  artifacts (screenshots, traces) via upload URLs
        │
        ▼
 card: "Prod validation for R-2026.12.3: 47 of 48 passed"  +  audit.record
```

## 1. Triggers

| Trigger | Who starts it | Approval |
| --- | --- | --- |
| Card button "Validate prod" on a release card | A person | The click, plus a local confirmation on a laptop |
| Release agent, after a deploy window closes | Agent proposes | Read-only suites run like a card click; suites with write steps need a Review |
| Hub schedule (for example 07:00 and 19:00 on weekdays) | EventBridge schedule calls the API | Pre-approved for the dedicated machine only |

The **thread id** is the release id for release validations and `prod-validation:<date>-<slot>`
for scheduled runs, so a release card and its validation result land in the same thread.

## 2. Versioning and allowlisting the suite

- The suite lives in its own repo (or a folder in an existing test repo). A release of the suite is
  a git tag, for example `prod-validation@1.4.0`, with `package-lock.json` and a pinned
  `@playwright/test` version, so the browser build is pinned too.
- A CI job in that repo builds a **bundle** (the tests, the lockfile, a manifest) and records its
  SHA-256 digest. An owner approves the version in the hub's Skills registry, and the hub signs the
  digest. Only signed versions can run.
- Manifest fields for this skill:
  - `runner.entry`: `run.sh` / `run.ps1`, which runs `npm ci` from the lockfile then
    `npx playwright test --reporter=json,html`.
  - `runner.inputs`: `environment` (only `prod` allowed), `tags` (for example `@smoke`, `@payments`),
    `release_id` (optional), all validated against a schema and passed as environment variables.
  - `runner.mode`: `read` if every test only reads. Tests that create anything in prod (a test
    order, a test payment) are tagged `@writes`, and a run that includes them is `change` mode, which
    needs a Review with a named approver.
  - `runner.needs`: Node version, Playwright browsers, network reach to the prod URLs.
- The hub never sends test code or a free-form command line. It sends `prod-validation@1.4.0` plus
  inputs. The runner refuses anything else.

## 3. Credentials and secrets on the machine

- The suite logs in with dedicated **test accounts**, never a person's own prod account and never
  real cardholder data. Payment tests use the processor's test card numbers or a test merchant.
- Secrets live in the company vault (for example HashiCorp Vault, AWS Secrets Manager reached with
  the person's SSO, or 1Password CLI; which one is an open decision). The runner fetches them at run
  time with the machine's or person's identity and passes them to the test process as environment
  variables. They are never in the suite repo, the bundle, the hub request or the result.
- On a laptop, a fallback is the OS keychain (macOS Keychain, Windows Credential Manager), filled
  once by the person.
- Playwright `storageState` files (saved logins) go to a per-run temp folder that is deleted after
  the run.
- Screenshots use Playwright's `mask` option on fields that show account numbers or personal data.
  Traces record network bodies and can hold tokens, so traces are kept only on failure
  (`trace: 'retain-on-failure'`) and pass through the runner's redaction step before upload.

## 4. When the machine is offline or asleep

- **Queue with a deadline.** Each run request sits in the hub with a TTL (for example 30 minutes
  after a deploy window, 2 hours for a scheduled run). A runner that reconnects picks up pending
  requests it is eligible for.
- **Pool, not person.** Runners opt in to `prod-validation` and report that they have the current
  bundle cached. The hub sends the request to the first eligible runner that is online. A run is
  claimed by one runner only, so it never runs twice.
- **Dedicated machine for schedules.** Scheduled runs target a desk machine or on-prem VM that is
  always on, plugged in, with sleep turned off (`caffeinate` on macOS, a power plan on Windows) and
  the runner installed as a system service. Laptops are a fallback for on-demand runs.
- **Keep awake during a run.** The runner holds a sleep assertion while a run is in progress and
  sends a heartbeat every 30 seconds. If heartbeats stop, the hub marks the run "interrupted" and
  can re-queue it once.
- **Missed is a signal.** If the TTL passes with no runner, the hub posts a card: "Prod validation
  for R-2026.12.3 did not run: no runner online". Its urgency rises if a release is waiting on it.

## 5. Results, screenshots and traces on the canvas

- The runner parses Playwright's JSON report into a `ValidationSummary`: suite version, total,
  passed, failed, flaky, skipped, duration, and for each failure the test title, file, error message
  (redacted) and artifact keys.
- Artifacts (screenshots on failure, traces on failure, the HTML report as a zip) upload to hub
  storage through short-lived upload URLs that the API issues for that run id. Where the files are
  stored and for how long (for example 30 days) is an open decision, because it depends on why the
  suite can't run in AWS.
- The card shows the summary as one line, a status chip (passed, failed, flaky, didn't run), the
  failed tests with screenshot thumbnails, and an "Open trace" action. A trace opens with
  `npx playwright show-trace <url>` locally, or through a deep link to a hub-hosted trace viewer.
- A failure on a release thread raises the card's urgency and tells the Release agent, which can
  propose a hold or rollback. That proposal is a Review, as always.

## 6. Audit

`audit.record` is called for: the request (trigger, who or which agent, inputs, thread id), the claim
(which runner and machine), the confirmation or pre-approval used, the run (suite version and
digest, start and end, exit status), the result summary digest and artifact keys, and any Review
decision for `@writes` runs. Secrets and raw trace contents are never written to the audit log.

## Alternative: a plain scheduled local job, without the runner

A machine runs the suite from the OS scheduler (`launchd`, cron or Windows Task Scheduler) and posts
results to a hub ingest endpoint, `POST /validation-results`, with a per-machine token.

| | Scheduled job | Hub runner |
| --- | --- | --- |
| Time to build | About 2 to 3 days | Part of the runner iteration |
| Start from a card or after a deploy | No, schedule only | Yes |
| Version allowlist and signing | Whatever is checked out on the machine | Enforced |
| Knows when a run was missed | Only if the hub alerts on a missing heartbeat | Yes, built in |
| Secrets | Same vault fetch | Same vault fetch |
| Results and artifacts on the canvas | Yes, through the ingest endpoint | Yes |

This is a sensible **stopgap**: build the ingest endpoint, the `ValidationSummary` model and the card
first, run the suite from a scheduled job on a dedicated machine, then switch the trigger to the hub
runner when it exists. The card and audit stay the same.

## Iteration slices

1. `ValidationSummary` model, `POST /validation-results` ingest, validation card, missed-run alert.
2. Scheduled job on a dedicated machine posting to the ingest endpoint (stopgap).
3. With the hub runner: `prod-validation` skill manifest, signed bundles, card button and Release
   agent trigger, runner pool and TTL queue.
4. `@writes` tests behind a Review.

## Open decisions (do not assume)

- Why the suite can't run in AWS (network reach to prod, policy, or account limits). The answer
  decides whether artifacts may be stored in AWS and whether an on-prem VM is allowed.
- Which vault holds the test-account secrets.
- Whether any tests write to prod, and who approves those runs.
- Which machine is the dedicated runner, and who owns it.
- Schedule times, TTLs and artifact retention.
