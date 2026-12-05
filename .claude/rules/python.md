---
paths:
  - "**/*.py"
  - "**/pyproject.toml"
---
# Python rules

- Python 3.12, full type hints, `from __future__ import annotations` not needed.
- Pydantic v2 models for anything crossing a process or network boundary; put them in
  `teamhub_shared.models`, never redefine them in a service.
- Format and lint with ruff (`make fmt`). The format hook runs after each edit.
- Async all the way in the API (`async def` routes, async DB drivers). No blocking I/O in handlers.
- Config comes from `teamhub_shared.config.Settings` (env vars prefixed `TEAMHUB_`); no `os.environ`
  reads scattered through the code.
- Logging: structured, no secrets, no cardholder data. Use `logging.getLogger(__name__)`.
- Tests live beside each package in `tests/`; name them `test_<behaviour>.py`. Prefer fakes over mocks
  for connectors (`teamhub_shared.connectors.fake`).
- Add dependencies with `uv add --package <pkg> <dep>` so `uv.lock` stays in sync.
