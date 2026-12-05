# Team Hub reporter for Playwright

Posts each run of the prod validation suite to Team Hub, with screenshots, traces and videos of
failed tests stored in S3. Design: [docs/prod-validation.md](../../docs/prod-validation.md).

## Use it

Copy `teamhub-reporter.mjs` into the suite repo (or reference it by path) and add it to
`playwright.config`:

```js
export default defineConfig({
  reporter: [
    ["list"],
    ["html", { open: "never" }],
    ["./teamhub-reporter.mjs", { team: "payments-core", suite: "prod-validation" }],
  ],
  use: { screenshot: "only-on-failure", trace: "retain-on-failure" },
  projects: [
    // Logs in once (OTP) and saves the session; later runs reuse it.
    { name: "setup", testMatch: /login\.setup\.ts/ },
    { name: "prod", dependencies: ["setup"], use: { storageState: ".auth/session.json" } },
  ],
});
```

Set these in the environment of the scheduled job (never in the config file):

| Variable | Meaning |
| --- | --- |
| `TEAMHUB_URL` | The hub API, e.g. `https://teamhub.example.internal` |
| `TEAMHUB_INGEST_TOKEN` | Ingest token, fetched from the vault or keychain at run time |
| `TEAMHUB_TEAM` | Team id, if not set in the config |
| `TEAMHUB_MACHINE` | A label for this machine, e.g. `desk-01` (not its hostname) |
| `TEAMHUB_SUITE_VERSION` | Suite tag or commit, e.g. `$(git describe --tags)` |
| `TEAMHUB_TRIGGER` | `schedule`, `release` or `manual` (default) |
| `TEAMHUB_RELEASE_ID` | For release runs: the release id, so the result joins its thread |

## What it sends

1. `POST /v1/validation/uploads` with the names, types and sizes of failed tests' screenshots,
   traces and videos (up to 5 per failure). The hub answers with presigned S3 PUT URLs, valid for
   15 minutes, and the reporter PUTs each file directly to S3. No AWS credentials on the machine.
2. `POST /v1/validation/results` with counts, failed test titles, the first line of each error and
   the S3 keys. The hub scrubs error text again (secrets, emails, card numbers) before storing it.

If the `setup` project fails, the run is reported as **didn't run: login failed**, which on the
canvas asks someone to refresh the saved session with a new OTP. If the hub can't be reached, the
reporter writes `teamhub-result.json` and the test run's own exit code is unchanged.

## Test

`node --test tools/playwright-reporter/*.test.mjs`
