"""What the runner does with one request. No network here, so it is easy to test.

Checks, in order, before anything runs:
1. the request has not expired and is for this runner's owner;
2. the pinned skill version is on disk and its digest still matches (no edited copies);
3. the skill only reads, and the inputs are exactly the manifest's, with a known repo alias;
4. the person says yes (or pre-allowed this skill when starting the runner).
Only then does the skill's script run: as this user, with a timeout, a minimal environment, fixed
arguments and no shell. Its output is filtered to the keys its manifest declares.
"""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from teamhub_shared.models import RunAck, RunnerHello, RunOutcome, RunRequest
from teamhub_shared.runner import SkillBundle, SkillRegistry, digest_of, short

from teamhub_runner import VERSION

Ask = Callable[[RunRequest, SkillBundle], bool]


@dataclass
class Runner:
    name: str
    owner: str
    repos: dict[str, Path]  # alias -> local path; the hub only ever sees the alias
    registry: SkillRegistry
    ask: Ask
    auto_yes: set[str] = field(default_factory=set)  # skill names the person pre-allowed
    log: Callable[[str], None] = print

    def hello(self) -> RunnerHello:
        return RunnerHello(
            runner=self.name,
            owner=self.owner,
            version=VERSION,
            skills=[b.ref for b in self.registry.bundles.values()],
        )

    def _reject(self, req: RunRequest, reason: str) -> list[RunAck | RunOutcome]:
        self.log(f"  refused {req.skill.ref}: {reason}")
        return [RunAck(request_id=req.id, decision="rejected", reason=reason)]

    def handle(self, req: RunRequest) -> list[RunAck | RunOutcome]:
        if req.expires_at <= datetime.now(UTC):
            return self._reject(req, "the request expired")
        if req.requested_by != self.owner:
            return self._reject(req, f"this runner only acts for {self.owner}")
        bundle = self.registry.bundles.get(req.skill.ref)
        if bundle is None:
            return self._reject(req, f"{req.skill.ref} is not on this machine")
        if digest_of(bundle.folder) != req.skill.digest:
            return self._reject(
                req, f"local copy of {req.skill.ref} differs from the pinned digest"
            )
        if bundle.manifest.mode != "read":
            return self._reject(req, "this example runner only runs read-only skills")
        if set(req.inputs) != set(bundle.manifest.inputs):
            return self._reject(req, f"inputs must be {sorted(bundle.manifest.inputs)}")
        repo = req.inputs.get("repo")
        if repo is not None and repo not in self.repos:
            return self._reject(req, f"unknown repo alias {repo!r}")

        pre_allowed = bundle.manifest.name in self.auto_yes
        if not pre_allowed and not self.ask(req, bundle):
            self.log("  you said no; nothing ran")
            return [RunAck(request_id=req.id, decision="declined", reason="said no")]
        ack = RunAck(request_id=req.id, decision="confirmed")
        return [ack, self.run(req, bundle)]

    def run(self, req: RunRequest, bundle: SkillBundle) -> RunOutcome:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"}
        for key, value in req.inputs.items():
            env[f"TEAMHUB_INPUT_{key.upper()}"] = str(self.repos[value]) if key == "repo" else value
        started = time.monotonic()
        self.log(f"  running {short(req.skill)}")
        try:
            proc = subprocess.run(  # noqa: S603 - fixed argv: this Python, isolated, the bundle's entry
                [sys.executable, "-I", bundle.manifest.entry],
                cwd=bundle.folder,
                env=env,
                capture_output=True,
                text=True,
                timeout=bundle.manifest.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return self._outcome(req, "timeout", {}, "the skill took too long", started)
        if proc.returncode != 0:
            last = (proc.stderr.strip().splitlines() or ["no output"])[-1]
            return self._outcome(req, "error", {}, last, started)
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return self._outcome(req, "error", {}, "the skill did not print JSON", started)
        allowed = set(bundle.manifest.outputs)
        output = {k: v for k, v in data.items() if k in allowed and _scalar(v)}
        return self._outcome(req, "ok", output, None, started)

    def _outcome(self, req, status, output, message, started) -> RunOutcome:
        out = RunOutcome(
            request_id=req.id,
            skill=req.skill,
            status=status,
            output=output,
            message=message,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        self.log(f"  {status} in {out.duration_ms} ms: {output or message}")
        return out


def _scalar(value: object) -> bool:
    return value is None or isinstance(value, str | int | bool)
