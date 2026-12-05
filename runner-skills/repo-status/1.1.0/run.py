"""repo-status 1.1.0: read-only. Prints one JSON object. Never fetches, never writes."""

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

REPO = os.environ["TEAMHUB_INPUT_REPO"]

GIT = shutil.which("git") or "/usr/bin/git"


def git(*args: str) -> str:
    out = subprocess.run(  # noqa: S603 - fixed git args, no shell
        [GIT, "-C", REPO, *args], capture_output=True, text=True, timeout=10, check=True
    )
    return out.stdout.strip()


def behind_ahead() -> tuple[int | None, int | None]:
    try:
        counts = git("rev-list", "--left-right", "--count", "origin/main...HEAD").split()
        return int(counts[0]), int(counts[1])
    except subprocess.CalledProcessError:
        return None, None  # no origin/main known locally


def last_fetch() -> str | None:
    fetch_head = Path(git("rev-parse", "--git-dir"))
    fetch_head = (
        fetch_head if fetch_head.is_absolute() else Path(REPO) / fetch_head
    ) / "FETCH_HEAD"
    if not fetch_head.exists():
        return None
    return datetime.fromtimestamp(fetch_head.stat().st_mtime, UTC).strftime("%Y-%m-%d %H:%M UTC")


behind, ahead = behind_ahead()
print(
    json.dumps(
        {
            "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "commit": git("rev-parse", "--short", "HEAD"),
            "changed_files": len(
                [line for line in git("status", "--porcelain").splitlines() if line]
            ),
            "behind": behind,
            "ahead": ahead,
            "last_fetch": last_fetch(),
        }
    )
)
