# Prod validation: a Playwright regression suite run on a local machine

Status: slice 1 is built (2026-12-05): results endpoint, S3 uploads through presigned URLs, the
validation card, missed-run cards and the Playwright reporter (see [Iteration slices](#iteration-slices)).
The rest is design. Builds on [hub-runner.md](hub-runner.md).

## Problem

The team has a Playwright regression suite that validates production after a release and on a
schedule. It runs on a person's machine today because **login needs a one-time passcode (OTP) that
is emailed to a mailbox**, and nothing can read that mailbox automatically yet. API access to a
shared mailbox has been requested. The hub should be able to start a run, know whether it happened,
and show the result on the canvas with screenshots and traces, with the same audit trail as
everything else.

The OTP is the deciding constraint, so this design has two stages:

- **Now: a person supplies the OTP.** The suite runs where that person is, through the hub runner
  (or a stopgap job), and pauses for the code.
- **Once mailbox API access lands: the suite reads the OTP itself.** At that point nothing ties it
  to a person's machine, and it can most likely move to a normal headless job (see section 8).

## Recommendation in one paragraph

Until the mailbox API is available, package the suite as a **runner skill** (`prod-validation`) and run it through the hub runner. Start
runs from a card button, from the Release agent after a deploy window, or from a hub schedule. Send
each request to a **pool** of opted-in runners, and make one of them an always-on **dedicated
machine** so scheduled runs don't depend on someone's laptop being awake. Fetch test-account
secrets on the machine at run time, never from the hub. Return a summary to the card and upload
screenshots and traces as run artifacts. If the runner isn't built yet, a plain scheduled job that
posts results to the hub is a workable stopgap (see the end of this doc). Handle the OTP by logging
in once per session and reusing the saved session, so a person types a code only when the session
expires (section 2). When mailbox API access lands, fetch the OTP in the suite and re-check whether
the runner is still needed for this suite at all (section 8).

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
 RunResult (summary JSON)  +  artifacts to S3 via presigned upload URLs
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

## 2. Getting past the OTP

### Now: a person in the loop

1. **Log in once, reuse the session.** A `login` setup project in Playwright signs in, waits for the
   OTP, and saves the session with `storageState` to an encrypted file on the machine (in the OS
   keychain or a file encrypted with a key from it). Every later run reuses it and skips the login
   page. A person only types an OTP when the session expires, which may be days rather than every
   run, depending on prod's session lifetime.
2. **When a code is needed, ask the right person.** The login step reaches the OTP screen and asks
   the runner for a code:
   - **On a laptop**, the runner shows a local dialog: "Enter the code sent to the test mailbox
     (expires in 5 minutes)". The code stays on the machine.
   - **On the dedicated machine**, nobody is at the screen, so the hub posts an inbox item to the
     on-duty person with a one-field form. The code travels hub → runner over the existing
     WebSocket, is used once, and is never stored, logged or written to audit (audit records only
     "OTP supplied by <person> at <time>").
3. **Time out cleanly.** If no code arrives before the OTP expires, the run ends as "didn't run:
   login needs an OTP", the card says so, and the request can be retried from the card.
4. **Scheduled runs and expired sessions.** For an early-morning schedule, the hub can ask for a code
   in a window the night before ("session expires before tomorrow's 07:00 run, refresh it now?") so a
   run doesn't stall waiting on someone asleep.

### Later: read the OTP from the shared mailbox

Once API access to the shared mailbox lands (for example Microsoft Graph or the Gmail API):

- A small helper in the suite, `getOtp({ after, recipient })`, polls the mailbox for the newest
  message to the test account sent after the login attempt, extracts the code with a fixed pattern,
  then marks the message read or moves it to a folder.
- **Scope the access tightly**: read-only, one mailbox only (for Graph, an application access policy
  that limits the app to that mailbox), credentials in the vault, rotated.
- **Avoid races**: give each test account its own address or alias, filter by recipient and
  timestamp, and run the login step with one worker so parallel runs don't take each other's codes.
- **Keep the session reuse** from step 1, so the mailbox is only read when a session expires.
- Mailbox contents are never copied to cards, logs, traces or audit.

### Ruled out

TOTP (an authenticator-app secret) for the test accounts is not available (confirmed 2026-12-05), so
email OTP stays, with the two stages above.

## 3. Versioning and allowlisting the suite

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

## 4. Credentials and secrets on the machine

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

## 5. When the machine is offline or asleep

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

## 6. Results, screenshots and traces on the canvas

- The suite's Playwright reporter (`tools/playwright-reporter/`) builds a `ValidationResult`: suite
  version, total, passed, failed, flaky, skipped, start and end, and for each failure the test
  title, file, first error line and artifact keys. The hub scrubs error text again (secrets, emails,
  card numbers) before storing it.
- **Artifacts live in S3** (decided 2026-12-05). The reporter asks the API for an upload grant
  (`POST /v1/validation/uploads`), and the API signs one presigned PUT URL per file with its **ECS
  task role**, valid for 15 minutes and bound to the key, content type, size and SSE-KMS
  encryption. The machine PUTs each file straight to S3 and never holds AWS credentials.
- Postgres stores only the summary and the S3 keys (`validation_runs`, append-only). Keys are
  checked against the team and suite prefix, so a run can't point at someone else's files.
- The bucket is private, encrypted with SSE-KMS, and expires objects after a set retention
  (30 days as a placeholder). Bucket policy and IAM are in `infra/README.md`.
- The card shows the summary as one line, the failed tests with their first error line, and links
  to each screenshot and trace. A link goes to `/v1/validation/artifacts?key=...`, which checks the
  key, records the access in audit and redirects to a fresh presigned GET valid for 5 minutes, so a
  link on a card never expires and never exposes a long-lived URL. A trace opens with
  `npx playwright show-trace <file>` or trace.playwright.dev.
- A failure on a release thread raises the card's urgency (85) and joins the release's thread. A
  Release agent proposal to hold or roll back is a Review, as always (not built yet).

## 7. Audit

`audit.record` is called for: the request (trigger, who or which agent, inputs, thread id), the claim
(which runner and machine), the confirmation or pre-approval used, the run (suite version and
digest, start and end, exit status), the result summary digest and artifact keys, and any Review
decision for `@writes` runs. Secrets and raw trace contents are never written to the audit log.

## 8. Does mailbox access remove the need to run locally?

Probably, yes. Once the suite can read its own OTP, a person's machine is no longer
needed for login, and the suite can run as an ordinary headless job: an ECS task or CodeBuild job in
AWS, or the team's existing CI. The hub then starts it server-side, like any other agent action, and
the hub runner isn't needed for this suite. The model, card, artifacts and audit in this doc stay
the same; only the place it runs changes.

Before moving it, confirm that nothing else ties it to a local machine:

- Prod is reachable from that environment (some login pages only accept traffic from corporate IP
  ranges, or flag cloud IPs as bots).
- Policy allows prod test accounts and their secrets to be used from that environment.
- The mailbox API can be called from there.

If any of those fails, keep running it on the dedicated machine through the hub runner, with the
mailbox helper in place of the person.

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
runner when it exists. The card and audit stay the same. The job has no way to ask for an OTP, so it
relies on the saved session: when the session expires, the job posts "didn't run: login needs an
OTP", and a person refreshes the session by running the login step once at that machine.

## Iteration slices

1. **Built** (2026-12-05): `ValidationResult` model, `POST /v1/validation/results`, S3 upload
   grants and artifact links, validation card, "didn't run" cards from `check-missed`, and the
   Playwright reporter. In the suite: the `login` setup project with session reuse.
2. Scheduled job on a dedicated machine posting to the ingest endpoint (stopgap).
3. With the hub runner: `prod-validation` skill manifest, signed bundles, card button and Release
   agent trigger, runner pool and TTL queue.
4. `@writes` tests behind a Review.
5. When mailbox access lands: `getOtp` helper, then decide whether to move the suite to a headless
   server-side job (section 8).

## Open decisions (do not assume)

- How long a prod login session lasts, which sets how often a person must type an OTP.
- Who is on duty to supply an OTP for scheduled runs on the dedicated machine.
- Which mailbox API (Graph, Gmail) and when access lands.
- Whether prod is reachable, and test accounts allowed, from AWS once the OTP is automated.
- Which vault holds the test-account secrets.
- Whether any tests write to prod, and who approves those runs.
- Which machine is the dedicated runner, and who owns it.
- Schedule times, TTLs and how long S3 keeps artifacts (30 days is a placeholder).
