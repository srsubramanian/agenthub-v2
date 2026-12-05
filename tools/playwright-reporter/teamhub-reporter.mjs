// Team Hub reporter for the Playwright prod validation suite (docs/prod-validation.md).
//
// Add it next to your usual reporters in playwright.config:
//   reporter: [["list"], ["html", { open: "never" }], ["./teamhub-reporter.mjs", { team: "payments-core" }]]
//
// At the end of a run it uploads screenshots, traces and videos of failed tests to S3 through
// short-lived upload URLs from the hub (the machine never holds AWS credentials), then posts the
// summary. If the hub can't be reached it writes teamhub-result.json and never fails the run.
import { readFileSync, statSync, writeFileSync } from "node:fs";
import { basename, extname, relative } from "node:path";

const MAX_FAILURES = 20;
const MAX_ARTIFACTS_PER_FAILURE = 5;
const MAX_BYTES = 50 * 1024 * 1024;
const TYPES = { ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".zip": "application/zip", ".webm": "video/webm" };

/** Flatten Playwright's tests into plain records (keeps summarize() testable without Playwright). */
export function collect(rootSuite, rootDir) {
  return rootSuite.allTests().map((test) => {
    const last = test.results.at(-1);
    return {
      title: test.titlePath().filter(Boolean).slice(2).join(" > ") || test.title,
      file: test.location?.file ? relative(rootDir, test.location.file) : null,
      project: test.parent?.project()?.name ?? "",
      outcome: test.outcome(), // expected | unexpected | flaky | skipped
      error: last?.error?.message ?? null,
      attachments: (last?.attachments ?? []).filter((a) => a.path).map((a) => ({ name: a.name, path: a.path })),
    };
  });
}

function firstLine(text) {
  if (!text) return null;
  return text.replace(/\x1b\[[0-9;]*m/g, "").split("\n").find((l) => l.trim())?.trim().slice(0, 280) ?? null;
}

function safeName(text) {
  return text.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "file";
}

/** Counts, failures and the files to upload. `loginProject` failing means the run never started. */
export function summarize(tests, { loginProject = "setup", status = "passed" } = {}) {
  const login = tests.filter((t) => t.project === loginProject);
  const real = tests.filter((t) => t.project !== loginProject);
  const count = (o) => real.filter((t) => t.outcome === o).length;
  const summary = {
    outcome: "completed",
    total: real.length,
    passed: count("expected"),
    failed: count("unexpected"),
    flaky: count("flaky"),
    skipped: count("skipped"),
    failures: [],
  };
  const uploads = [];
  if (login.some((t) => t.outcome === "unexpected")) {
    return { summary: { ...summary, outcome: "not_run", not_run_reason: "login_failed", total: 0, passed: 0, failed: 0, flaky: 0, skipped: 0 }, uploads };
  }
  if (real.length === 0 && (status === "interrupted" || status === "timedout" || status === "failed")) {
    return { summary: { ...summary, outcome: "not_run", not_run_reason: "machine_error" }, uploads };
  }
  real
    .filter((t) => t.outcome === "unexpected")
    .slice(0, MAX_FAILURES)
    .forEach((t, i) => {
      const names = [];
      for (const a of t.attachments) {
        const ext = extname(a.path).toLowerCase();
        if (!TYPES[ext] || names.length >= MAX_ARTIFACTS_PER_FAILURE) continue;
        const name = `${i + 1}-${safeName(a.name || basename(a.path, ext))}-${names.length + 1}${ext}`;
        names.push(name);
        uploads.push({ name, path: a.path, content_type: TYPES[ext] });
      }
      summary.failures.push({ title: t.title.slice(0, 200), file: t.file, error: firstLine(t.error), artifacts: names });
    });
  return { summary, uploads };
}

async function call(url, token, path, body) {
  const res = await fetch(url.replace(/\/$/, "") + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${path} answered ${res.status}: ${(await res.text()).slice(0, 200)}`);
  return res.json();
}

/** PUT each file to its presigned URL. Returns name -> S3 key for the files that made it. */
async function upload(opts, files) {
  const sized = files
    .map((f) => ({ ...f, size: statSync(f.path).size }))
    .filter((f) => f.size > 0 && f.size <= MAX_BYTES);
  if (sized.length === 0) return {};
  const grant = await call(opts.url, opts.token, "/v1/validation/uploads", {
    team: opts.team,
    suite: opts.suite,
    files: sized.map(({ name, content_type, size }) => ({ name, content_type, size })),
  });
  const keys = {};
  for (const slot of grant.files) {
    const file = sized.find((f) => f.name === slot.name);
    const res = await fetch(slot.url, { method: "PUT", headers: slot.headers, body: readFileSync(file.path) });
    if (res.ok) keys[slot.name] = slot.key;
    else console.warn(`[teamhub] upload of ${slot.name} failed: ${res.status}`);
  }
  return keys;
}

export default class TeamHubReporter {
  constructor(options = {}) {
    const env = process.env;
    this.opts = {
      url: options.url ?? env.TEAMHUB_URL,
      token: env.TEAMHUB_INGEST_TOKEN, // from the vault or keychain, never from the config file
      team: options.team ?? env.TEAMHUB_TEAM,
      suite: options.suite ?? env.TEAMHUB_SUITE ?? "prod-validation",
      suiteVersion: options.suiteVersion ?? env.TEAMHUB_SUITE_VERSION ?? "dev",
      machine: options.machine ?? env.TEAMHUB_MACHINE ?? "unnamed",
      trigger: env.TEAMHUB_TRIGGER ?? options.trigger ?? "manual",
      releaseId: env.TEAMHUB_RELEASE_ID ?? null,
      scheduledFor: env.TEAMHUB_SCHEDULED_FOR ?? null,
      loginProject: options.loginProject ?? "setup",
      reportUrl: options.reportUrl ?? env.TEAMHUB_REPORT_URL ?? null,
    };
  }

  onBegin(config, suite) {
    this.rootDir = config.rootDir;
    this.suite = suite;
    this.startedAt = new Date();
  }

  async onEnd(result) {
    const { summary, uploads } = summarize(collect(this.suite, this.rootDir), {
      loginProject: this.opts.loginProject,
      status: result.status,
    });
    const o = this.opts;
    const body = {
      team: o.team,
      suite: o.suite,
      suite_version: o.suiteVersion,
      machine: o.machine,
      trigger: o.trigger,
      release_id: o.releaseId,
      scheduled_for: o.scheduledFor,
      report_url: o.reportUrl,
      started_at: this.startedAt.toISOString(),
      finished_at: new Date().toISOString(),
      ...summary,
    };
    try {
      if (!o.url || !o.team) throw new Error("set TEAMHUB_URL and TEAMHUB_TEAM (or reporter options)");
      const keys = uploads.length ? await upload(o, uploads).catch((e) => (console.warn(`[teamhub] ${e.message}`), {})) : {};
      body.failures = body.failures.map((f) => ({ ...f, artifacts: f.artifacts.map((n) => keys[n]).filter(Boolean) }));
      const run = await call(o.url, o.token, "/v1/validation/results", body);
      console.log(`[teamhub] posted ${run.status} run ${run.id} to ${run.thread_id}`);
    } catch (e) {
      body.failures = body.failures.map((f) => ({ ...f, artifacts: [] }));
      writeFileSync("teamhub-result.json", JSON.stringify(body, null, 2));
      console.warn(`[teamhub] could not post the result (${e.message}); saved teamhub-result.json`);
    }
  }
}
