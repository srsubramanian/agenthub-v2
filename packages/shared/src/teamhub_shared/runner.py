"""Hub runner skills: versioned bundles, the registry, and the cards a run becomes.

A runner skill is a folder ``runner-skills/<name>/<version>/`` holding ``skill.json`` (the
manifest) and its script. Versions follow semver and never change once published: a fix is a new
version. The **digest** (sha256 over every file in the folder) pins the exact bytes, so a request
names ``name@version`` plus digest, the runner refuses anything whose local copy differs, and the
result and audit say which digest ran.

``runner-skills/registry.json`` says, per skill, which version is the **default** and which are
**allowed**. Upgrading moves the default; rolling back moves it back (or drops a bad version from
``allowed``). Runners keep every version they hold, so a rollback needs no download.

In production the bundles come signed from the Skills registry. This module is the local stand-in;
both the API and the runner use it.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from teamhub_shared.models import (
    AgentName,
    Area,
    Card,
    CardKind,
    RunOutcome,
    RunRequest,
    SkillManifest,
    SkillRef,
    SkillVersionInfo,
    Source,
)
from teamhub_shared.parts import (
    ActionBarPart,
    CalloutPart,
    CardAction,
    Status,
    StatusItem,
    StatusListPart,
    TextPart,
    Tone,
)

AGENT = AgentName.assistant  # runs happen at a person's request, not on an agent's schedule
DEFAULT_DIR = Path(__file__).resolve().parents[4] / "runner-skills"


def _semver_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def digest_of(folder: Path) -> str:
    """sha256 over every file's relative path and bytes, in a stable order."""
    h = hashlib.sha256()
    for path in sorted(
        p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    ):
        h.update(path.relative_to(folder).as_posix().encode() + b"\0")
        h.update(path.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


@dataclass(frozen=True)
class SkillBundle:
    manifest: SkillManifest
    folder: Path
    digest: str

    @property
    def ref(self) -> SkillRef:
        return SkillRef(name=self.manifest.name, version=self.manifest.version, digest=self.digest)


class SkillRegistry:
    """Every skill version on disk, plus which version is the default and which are allowed."""

    def __init__(self, bundles: dict[str, SkillBundle], policy: dict[str, dict]) -> None:
        self.bundles = bundles  # "name@version" -> bundle
        self.policy = policy

    @classmethod
    def load(cls, root: Path = DEFAULT_DIR) -> "SkillRegistry":
        bundles: dict[str, SkillBundle] = {}
        for manifest_path in sorted(root.glob("*/*/skill.json")):
            folder = manifest_path.parent
            manifest = SkillManifest.model_validate_json(manifest_path.read_text())
            if (manifest.name, manifest.version) != (folder.parent.name, folder.name):
                raise ValueError(f"{manifest_path}: name and version must match the folder")
            bundles[f"{manifest.name}@{manifest.version}"] = SkillBundle(
                manifest, folder, digest_of(folder)
            )
        policy_path = root / "registry.json"
        policy = json.loads(policy_path.read_text()) if policy_path.exists() else {}
        return cls(bundles, policy)

    def versions(self, name: str) -> list[SkillBundle]:
        found = [b for b in self.bundles.values() if b.manifest.name == name]
        return sorted(found, key=lambda b: _semver_key(b.manifest.version))

    def allowed(self, name: str, version: str) -> bool:
        return version in self.policy.get(name, {}).get("allowed", [])

    def default(self, name: str) -> str | None:
        return self.policy.get(name, {}).get("default")

    def resolve(self, name: str, version: str | None, inputs: dict[str, str]) -> SkillBundle:
        """The hub's check before it sends anything. Raises ValueError with a plain reason."""
        version = version or self.default(name)
        if version is None or f"{name}@{version}" not in self.bundles:
            raise ValueError(f"{name}@{version or '?'} is not a known skill version")
        if not self.allowed(name, version):
            raise ValueError(
                f"{name}@{version} is withdrawn; allowed: {self.policy[name]['allowed']}"
            )
        bundle = self.bundles[f"{name}@{version}"]
        if set(inputs) != set(bundle.manifest.inputs):
            raise ValueError(f"{name}@{version} takes inputs {sorted(bundle.manifest.inputs)}")
        if bundle.manifest.mode != "read":
            raise ValueError(f"{name}@{version} changes state and needs a Review first")
        return bundle

    def catalog(self) -> list[SkillVersionInfo]:
        return [
            SkillVersionInfo(
                **b.ref.model_dump(),
                mode=b.manifest.mode,
                description=b.manifest.description,
                changes=b.manifest.changes,
                default=self.default(b.manifest.name) == b.manifest.version,
                allowed=self.allowed(b.manifest.name, b.manifest.version),
            )
            for name in sorted({b.manifest.name for b in self.bundles.values()})
            for b in self.versions(name)
        ]


# --- Threads and cards ----------------------------------------------------------------------------


def run_thread(skill: str, owner: str, inputs: dict[str, str]) -> str:
    target = inputs.get("repo", "")
    return f"{skill}:{owner}:{target}" if target else f"{skill}:{owner}"


def card_id_for(thread_id: str) -> str:
    return "card_rn_" + hashlib.sha256(thread_id.encode()).hexdigest()[:12]


def short(ref: SkillRef) -> str:
    return f"{ref.ref} ({ref.digest[7:19]})"


def _base(req: RunRequest, **frame) -> Card:
    return Card(
        id=req.card_id,
        team=req.team,
        agent=AGENT,
        thread_id=req.thread_id,
        kind=CardKind.info,
        area=Area.environments,
        owner=req.requested_by,
        audience=[req.requested_by],
        sources=[Source(system="runner", ref=f"{req.runner}:{req.id}")],
        actions=[CardAction.open_detail, CardAction.pin],
        **frame,
    )


def waiting_card(req: RunRequest) -> Card:
    return _base(
        req,
        title=f"Waiting for you to confirm on {req.runner}",
        why=f"{req.skill.ref} was sent to your runner; it asks before it runs",
        urgency=35,
        parts=[
            CalloutPart(
                tone=Tone.info,
                text=f"Answer y or n in the runner window on {req.runner}. "
                "The request expires in 5 minutes.",
            ),
            TextPart(
                text=f"Skill {short(req.skill)}, inputs: "
                + ", ".join(f"{k}={v}" for k, v in req.inputs.items())
            ),
        ],
    )


def declined_card(req: RunRequest, decision: str, reason: str | None) -> Card:
    said = "You said no on" if decision == "declined" else "Refused by"
    return _base(
        req,
        title=f"{req.skill.name} didn't run on {req.runner}",
        why=(f"{said} {req.runner}" + (f": {reason}" if reason else ""))[:200],
        urgency=15,
        parts=[TextPart(text=f"Nothing ran. Skill {short(req.skill)}.")],
    )


def outcome_card(req: RunRequest, out: RunOutcome) -> Card:
    ran = f"Ran {short(out.skill)} in {out.duration_ms} ms, read only"
    if out.status != "ok":
        return _base(
            req,
            title=f"{req.skill.name} failed on {req.runner}",
            why=(out.message or f"The skill ended with status {out.status}")[:200],
            urgency=40,
            parts=[CalloutPart(tone=Tone.warn, text=out.message or out.status), TextPart(text=ran)],
        )
    o = out.output
    repo = req.inputs.get("repo", "repo")
    dirty = int(o.get("changed_files") or 0)
    items = [
        StatusItem(label="Branch", status=Status.ok, detail=str(o.get("branch"))),
        StatusItem(label="Commit", status=Status.ok, detail=str(o.get("commit"))),
        StatusItem(
            label="Local changes",
            status=Status.warn if dirty else Status.ok,
            detail=f"{dirty} file(s) changed" if dirty else "clean",
        ),
    ]
    why = f"{dirty} local change(s)" if dirty else "No local changes"
    behind = o.get("behind")
    if "behind" in o:  # only versions that report it (1.1.0 and later)
        if behind is None:
            items.append(
                StatusItem(label="vs origin/main", status=Status.unknown, detail="unknown")
            )
        else:
            items.append(
                StatusItem(
                    label="vs origin/main",
                    status=Status.warn if behind else Status.ok,
                    detail=f"{behind} behind, {o.get('ahead', 0)} ahead",
                )
            )
            why = (f"{behind} commit(s) behind origin/main" if behind else "Up to date") + (
                f", {dirty} local change(s)" if dirty else ""
            )
        items.append(
            StatusItem(
                label="Last fetch", status=Status.ok, detail=str(o.get("last_fetch") or "never")
            )
        )
    return _base(
        req,
        title=f"{repo} on {req.runner}: {o.get('branch')} at {o.get('commit')}"[:120],
        why=why,
        urgency=45 if (behind or dirty) else 20,
        parts=[
            StatusListPart(title="On your machine", items=items),
            TextPart(text=ran),
            ActionBarPart(actions=[CardAction.open_detail, CardAction.pin]),
        ],
    )
