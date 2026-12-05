// Run with: node --test tools/playwright-reporter/
import assert from "node:assert/strict";
import { test } from "node:test";
import { summarize } from "./teamhub-reporter.mjs";

const t = (title, outcome, extra = {}) => ({ title, file: "checkout.spec.ts", project: "prod", outcome, error: null, attachments: [], ...extra });

test("counts outcomes and skips the login project", () => {
  const { summary } = summarize([
    t("login", "expected", { project: "setup" }),
    t("a", "expected"),
    t("b", "flaky"),
    t("c", "skipped"),
  ]);
  assert.deepEqual(
    { total: summary.total, passed: summary.passed, flaky: summary.flaky, skipped: summary.skipped, outcome: summary.outcome },
    { total: 3, passed: 1, flaky: 1, skipped: 1, outcome: "completed" },
  );
});

test("a failed login means the run did not run", () => {
  const { summary } = summarize([t("login", "unexpected", { project: "setup" }), t("a", "skipped")]);
  assert.equal(summary.outcome, "not_run");
  assert.equal(summary.not_run_reason, "login_failed");
});

test("failures carry their first error line and named artifacts", () => {
  const { summary, uploads } = summarize([
    t("pays", "unexpected", {
      error: "\x1b[31mExpected 200\x1b[0m\n  at checkout.spec.ts:12",
      attachments: [
        { name: "screenshot", path: "/tmp/test-failed-1.png" },
        { name: "trace", path: "/tmp/trace.zip" },
        { name: "log", path: "/tmp/stdout.txt" },
      ],
    }),
  ]);
  assert.equal(summary.failed, 1);
  assert.equal(summary.failures[0].error, "Expected 200");
  assert.deepEqual(summary.failures[0].artifacts, ["1-screenshot-1.png", "1-trace-2.zip"]);
  assert.deepEqual(uploads.map((u) => u.content_type), ["image/png", "application/zip"]);
});

test("a crash before any test is a machine error", () => {
  const { summary } = summarize([], { status: "interrupted" });
  assert.equal(summary.not_run_reason, "machine_error");
});
