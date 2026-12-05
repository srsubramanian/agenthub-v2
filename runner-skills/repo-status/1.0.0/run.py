"""repo-status 1.0.0: read-only. Prints one JSON object. Never fetches, never writes."""

import json
import os
import shutil
import subprocess

GIT = shutil.which("git") or "/usr/bin/git"


def git(*args: str) -> str:
    repo = os.environ["TEAMHUB_INPUT_REPO"]
    out = subprocess.run(  # noqa: S603 - fixed git args, no shell
        [GIT, "-C", repo, *args], capture_output=True, text=True, timeout=10, check=True
    )
    return out.stdout.strip()


print(
    json.dumps(
        {
            "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "commit": git("rev-parse", "--short", "HEAD"),
            "changed_files": len(
                [line for line in git("status", "--porcelain").splitlines() if line]
            ),
        }
    )
)
