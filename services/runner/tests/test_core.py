import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from teamhub_runner.core import Runner
from teamhub_shared.models import RunAck, RunOutcome, RunRequest
from teamhub_shared.runner import DEFAULT_DIR, SkillRegistry, card_id_for, run_thread

GIT = shutil.which("git") or "/usr/bin/git"


def git(repo: Path, *args: str) -> None:
    subprocess.run([GIT, "-C", str(repo), *args], check=True, capture_output=True)  # noqa: S603


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "t")
    (path / "a.txt").write_text("a")
    git(path, "add", ".")
    git(path, "commit", "-qm", "first")
    return path


@pytest.fixture
def skills(tmp_path: Path) -> Path:
    root = tmp_path / "runner-skills"
    shutil.copytree(DEFAULT_DIR, root, ignore=shutil.ignore_patterns("__pycache__"))
    return root


def make_runner(repo: Path, skills: Path = DEFAULT_DIR, answer: bool = True, **kw) -> Runner:
    asked: list[str] = []

    def ask(req, bundle):
        asked.append(req.skill.ref)
        return answer

    runner = Runner(
        name="my-laptop",
        owner="priya.n",
        repos={"agenthub-v2": repo},
        registry=SkillRegistry.load(skills),
        ask=ask,
        log=lambda _: None,
        **kw,
    )
    runner.asked = asked  # type: ignore[attr-defined]
    return runner


def request(runner: Runner, version: str = "1.1.0", **change) -> RunRequest:
    thread = run_thread("repo-status", "priya.n", {"repo": "agenthub-v2"})
    body = {
        "team": "payments-core",
        "skill": runner.registry.bundles[f"repo-status@{version}"].ref,
        "inputs": {"repo": "agenthub-v2"},
        "requested_by": "priya.n",
        "runner": runner.name,
        "thread_id": thread,
        "card_id": card_id_for(thread),
        "expires_at": datetime.now(UTC) + timedelta(minutes=5),
    }
    return RunRequest(**{**body, **change})


def test_hello_lists_every_version_it_holds(repo):
    hello = make_runner(repo).hello()
    assert sorted(s.ref for s in hello.skills) == ["repo-status@1.0.0", "repo-status@1.1.0"]


def test_asks_then_runs_the_pinned_version(repo):
    (repo / "b.txt").write_text("new")
    runner = make_runner(repo)
    ack, out = runner.handle(request(runner))
    assert isinstance(ack, RunAck) and ack.decision == "confirmed"
    assert isinstance(out, RunOutcome) and out.status == "ok", out.message
    assert runner.asked == ["repo-status@1.1.0"]
    assert out.skill.ref == "repo-status@1.1.0"
    assert out.output["branch"] == "main" and out.output["changed_files"] == 1
    assert out.output["behind"] is None  # no origin/main in this repo


def test_old_version_reports_only_its_own_outputs(repo):
    runner = make_runner(repo)
    _, out = runner.handle(request(runner, "1.0.0"))
    assert out.status == "ok" and set(out.output) == {"branch", "commit", "changed_files"}


def test_saying_no_runs_nothing(repo):
    runner = make_runner(repo, answer=False)
    replies = runner.handle(request(runner))
    assert [r.decision for r in replies] == ["declined"]


def test_pre_allowed_skill_does_not_ask(repo):
    runner = make_runner(repo, auto_yes={"repo-status"})
    ack, out = runner.handle(request(runner))
    assert ack.decision == "confirmed" and out.status == "ok" and runner.asked == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"expires_at": datetime.now(UTC) - timedelta(seconds=1)}, "expired"),
        ({"requested_by": "sam.k"}, "only acts for priya.n"),
        ({"inputs": {"repo": "secrets"}}, "unknown repo alias"),
        ({"inputs": {"path": "/etc"}}, "inputs must be"),
    ],
)
def test_refuses_bad_requests_without_asking(repo, change, reason):
    runner = make_runner(repo)
    (reply,) = runner.handle(request(runner, **change))
    assert reply.decision == "rejected" and reason in reply.reason
    assert runner.asked == []


def test_refuses_a_version_it_does_not_hold(repo):
    runner = make_runner(repo)
    req = request(runner)
    req = req.model_copy(update={"skill": req.skill.model_copy(update={"version": "2.0.0"})})
    (reply,) = runner.handle(req)
    assert reply.decision == "rejected" and "not on this machine" in reply.reason


def test_refuses_an_edited_local_copy(repo, skills):
    runner = make_runner(repo, skills)
    req = request(runner)  # pinned to the digest the hub knows
    script = skills / "repo-status" / "1.1.0" / "run.py"
    script.write_text(script.read_text() + "\nprint('sneaky')\n")
    (reply,) = runner.handle(req)
    assert reply.decision == "rejected" and "differs from the pinned digest" in reply.reason
    assert runner.asked == []


def test_a_failing_skill_comes_back_as_an_error(tmp_path):
    runner = make_runner(tmp_path / "not-a-repo")
    (tmp_path / "not-a-repo").mkdir()
    _, out = runner.handle(request(runner))
    assert out.status == "error" and out.output == {}
