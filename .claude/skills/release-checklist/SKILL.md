---
name: release-checklist
description: Walk a Team Hub release through its go/no-go checklist (change ticket, tests, freeze window, approvals, rollback plan). Use before tagging or deploying a Team Hub release, or when asked for release readiness.
---
# Release checklist

Work through each item and report a table of pass / fail / unknown with the source you checked.
Never deploy, tag or change a ticket yourself; produce the go/no-go draft for a named approver.

1. **Change ticket** exists, is approved, and its window matches the deploy calendar.
2. **Freeze windows**: the window does not overlap a freeze or another team's conflicting release.
3. **CI**: main is green; `make test`, `make lint`, `make web-test` pass on the release commit.
4. **Migrations**: new files in `migrations/` are forward-only, idempotent, and reviewed.
5. **Contract**: `web/openapi.json` matches the API (`make types` produces no diff).
6. **Agent safety**: no new connector write methods; new state-changing actions go through a Review.
7. **Evals**: agent evals pass at or above the last release's score.
8. **Rollback plan**: previous image tag recorded; migration rollback note if any.
9. **Approver**: name the go/no-go approver for this release.

Output: the table, a one-paragraph go/no-go draft, and the open risks ranked by impact.
