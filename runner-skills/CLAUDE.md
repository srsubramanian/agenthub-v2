# runner-skills

The skills a hub runner may run, as versioned bundles: `<name>/<semver>/skill.json` + its script.
`registry.json` says which version of each skill is the **default** and which are **allowed**.
Design: `docs/hub-runner.md` (Versioning). Loader and digests: `teamhub_shared.runner`.

## Rules

- **A published version never changes.** Do not edit any file under an existing `<semver>/`
  folder, not even a comment: the sha256 digest covers every file, and runners refuse a bundle
  whose digest differs. A fix or improvement is a **new version folder**.
- **Upgrade** = add the new folder, add it to `allowed`, move `default`. **Roll back** = move
  `default` back. **Withdraw** = remove the version from `allowed` (requests for it get 422). Keep
  the folder so the history stays readable.
- Folder name, `skill.json` `name` and `version` must agree (the loader refuses otherwise). Say
  what changed since the last version in `changes`.
- **`mode` is `read`.** A skill must not change anything on the machine or in any system. `change`
  skills need a Review and are not built.
- **Declare inputs and outputs.** The runner passes only declared inputs and returns only declared
  output keys, as short scalar values. No secrets, hostnames, paths outside the repo alias, or raw
  logs in the output.
- Scripts use the standard library only, take no shell input and finish inside `timeout_seconds`.
- Add or update a test in `packages/shared/tests/test_runner.py` or `services/runner/tests/` for
  every new version.
