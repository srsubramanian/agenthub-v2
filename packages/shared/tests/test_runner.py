import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from teamhub_shared.models import RunOutcome, RunRequest
from teamhub_shared.runner import (
    DEFAULT_DIR,
    SkillRegistry,
    card_id_for,
    digest_of,
    outcome_card,
    run_thread,
)


@pytest.fixture
def skills(tmp_path: Path) -> Path:
    root = tmp_path / "runner-skills"
    shutil.copytree(DEFAULT_DIR, root, ignore=shutil.ignore_patterns("__pycache__"))
    return root


def test_loads_every_version_with_a_digest():
    reg = SkillRegistry.load(DEFAULT_DIR)
    assert [b.manifest.version for b in reg.versions("repo-status")] == ["1.0.0", "1.1.0"]
    for bundle in reg.bundles.values():
        assert bundle.digest.startswith("sha256:") and len(bundle.digest) == 71


def test_digest_is_stable_and_changes_when_a_file_changes(skills: Path):
    folder = skills / "repo-status" / "1.1.0"
    before = digest_of(folder)
    assert digest_of(folder) == before
    (folder / "run.py").write_text((folder / "run.py").read_text() + "\n# edited\n")
    assert digest_of(folder) != before


def test_versions_have_different_digests():
    reg = SkillRegistry.load(DEFAULT_DIR)
    a, b = reg.versions("repo-status")
    assert a.digest != b.digest


def test_resolve_uses_the_default_when_no_version_is_given():
    reg = SkillRegistry.load(DEFAULT_DIR)
    assert reg.resolve("repo-status", None, {"repo": "x"}).manifest.version == "1.1.0"
    assert reg.resolve("repo-status", "1.0.0", {"repo": "x"}).manifest.version == "1.0.0"


def test_resolve_refuses_withdrawn_unknown_and_wrong_inputs(skills: Path):
    (skills / "registry.json").write_text(
        json.dumps({"repo-status": {"default": "1.0.0", "allowed": ["1.0.0"]}})
    )
    reg = SkillRegistry.load(skills)
    with pytest.raises(ValueError, match="withdrawn"):
        reg.resolve("repo-status", "1.1.0", {"repo": "x"})
    with pytest.raises(ValueError, match="not a known"):
        reg.resolve("repo-status", "9.9.9", {"repo": "x"})
    with pytest.raises(ValueError, match="not a known"):
        reg.resolve("nope", None, {})
    with pytest.raises(ValueError, match="takes inputs"):
        reg.resolve("repo-status", None, {"path": "/etc"})


def test_rollback_is_moving_the_default(skills: Path):
    (skills / "registry.json").write_text(
        json.dumps({"repo-status": {"default": "1.0.0", "allowed": ["1.0.0", "1.1.0"]}})
    )
    reg = SkillRegistry.load(skills)
    assert reg.resolve("repo-status", None, {"repo": "x"}).manifest.version == "1.0.0"
    catalog = {c.ref: c for c in reg.catalog()}
    assert catalog["repo-status@1.0.0"].default and not catalog["repo-status@1.1.0"].default


def test_manifest_must_match_its_folder(skills: Path):
    shutil.move(skills / "repo-status" / "1.0.0", skills / "repo-status" / "1.0.9")
    with pytest.raises(ValueError, match="must match the folder"):
        SkillRegistry.load(skills)


def _request(version: str) -> RunRequest:
    bundle = SkillRegistry.load(DEFAULT_DIR).bundles[f"repo-status@{version}"]
    thread = run_thread("repo-status", "priya.n", {"repo": "agenthub-v2"})
    return RunRequest(
        team="payments-core",
        skill=bundle.ref,
        inputs={"repo": "agenthub-v2"},
        requested_by="priya.n",
        runner="my-laptop",
        thread_id=thread,
        card_id=card_id_for(thread),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


def _rows(card) -> dict[str, str]:
    return {i.label: i.detail for i in card.parts[0].items}


def test_outcome_card_shows_what_the_version_reports():
    old = _request("1.0.0")
    out = RunOutcome(
        request_id=old.id,
        skill=old.skill,
        status="ok",
        output={"branch": "main", "commit": "15ed880", "changed_files": 0},
        duration_ms=40,
    )
    card = outcome_card(old, out)
    assert set(_rows(card)) == {"Branch", "Commit", "Local changes"}
    assert card.urgency == 20 and "repo-status@1.0.0" in card.parts[1].text

    new = _request("1.1.0")
    out = out.model_copy(
        update={
            "skill": new.skill,
            "request_id": new.id,
            "output": {**out.output, "behind": 3, "ahead": 0, "last_fetch": "2026-12-05 09:00"},
        }
    )
    card = outcome_card(new, out)
    assert _rows(card)["vs origin/main"] == "3 behind, 0 ahead"
    assert card.why == "3 commit(s) behind origin/main" and card.urgency == 45
    assert card.thread_id == "repo-status:priya.n:agenthub-v2"


def test_failed_run_card_says_why():
    req = _request("1.1.0")
    out = RunOutcome(
        request_id=req.id, skill=req.skill, status="error", message="not a git repo", duration_ms=5
    )
    card = outcome_card(req, out)
    assert "failed" in card.title and card.why == "not a git repo"
