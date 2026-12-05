#!/usr/bin/env python3
"""Check the Team Hub design guardrails that code can check.

The principles live in docs/team-hub-brief.md and the root CLAUDE.md. Most of them need judgement
and are reviewed by people and the `reviewer` agent. This script checks the ones a machine can
check, and fails with file:line for each break. It uses only the standard library so CI, `make
lint` and the Claude Code Stop hook can all run it without installing anything.

Run: python3 tools/check_guardrails.py
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "node_modules", "dist", "build", "__pycache__", "generated"}

Problem = tuple[str, str]  # (where, what)


def files(base: str, suffixes: tuple[str, ...], *, tests: bool = False) -> Iterator[Path]:
    root = ROOT / base
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        parts = set(path.relative_to(ROOT).parts)
        if parts & SKIP_DIRS:
            continue
        if not tests and ("tests" in parts or path.name.startswith("test_")):
            continue
        yield path


def lines(path: Path) -> Iterator[tuple[int, str]]:
    yield from enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)


def where(path: Path, number: int) -> str:
    return f"{path.relative_to(ROOT)}:{number}"


def brief_is_loaded() -> list[Problem]:
    """The brief is in the repo and every Claude Code session loads it."""
    problems: list[Problem] = []
    if not (ROOT / "docs/team-hub-brief.md").is_file():
        problems.append(("docs/team-hub-brief.md", "the project brief is missing"))
    claude_md = ROOT / "CLAUDE.md"
    text = claude_md.read_text(encoding="utf-8")
    if "@docs/team-hub-brief.md" not in text:
        problems.append(("CLAUDE.md", "must import the brief with @docs/team-hub-brief.md"))
    count = len(text.splitlines())
    if count > 200:
        problems.append(("CLAUDE.md", f"{count} lines; keep it under 200"))
    return problems


MODEL_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(anthropic|langchain_anthropic|langchain_aws)\b|['\"]bedrock-runtime['\"]"
)
LLM_MODULE = "packages/shared/src/teamhub_shared/llm.py"


def model_calls_go_through_llm() -> list[Problem]:
    """All model calls go through teamhub_shared.llm (Bedrock in prod, Anthropic API locally)."""
    problems: list[Problem] = []
    for base in ("packages", "services"):
        for path in files(base, (".py",)):
            if path.relative_to(ROOT).as_posix() == LLM_MODULE:
                continue
            for number, line in lines(path):
                if MODEL_IMPORT.search(line):
                    problems.append(
                        (where(path, number), "model SDK used outside teamhub_shared.llm")
                    )
    return problems


def one_codebase_two_processes() -> list[Problem]:
    """The API and the agent worker share code only through teamhub_shared."""
    problems: list[Problem] = []
    pairs = (("services/agents", "teamhub_api"), ("services/api", "teamhub_agents"))
    for base, forbidden in pairs:
        pattern = re.compile(rf"^\s*(?:import|from)\s+{forbidden}\b")
        for path in files(base, (".py",), tests=True):
            for number, line in lines(path):
                if pattern.search(line):
                    problems.append(
                        (where(path, number), f"imports {forbidden}; share through teamhub_shared")
                    )
    return problems


HISTORY_WRITE = re.compile(
    r"\b(update|delete\s+from|truncate(?:\s+table)?)\s+(?:only\s+)?(card_versions|canvas_events)\b",
    re.IGNORECASE,
)


def history_is_append_only() -> list[Problem]:
    """card_versions and canvas_events are never updated or deleted; undo writes a newer row."""
    problems: list[Problem] = []
    for base, suffixes in (
        ("migrations", (".sql",)),
        ("packages", (".py", ".sql")),
        ("services", (".py", ".sql")),
    ):
        for path in files(base, suffixes):
            for number, line in lines(path):
                match = HISTORY_WRITE.search(line)
                if match:
                    problems.append(
                        (where(path, number), f"changes history table {match.group(2)}")
                    )
    return problems


# A hex colour, or rgb()/hsl() not built from a theme variable
# (rgba(var(--th-bad-rgb), 0.1) is fine).
COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|hsla)\((?!\s*var\(--th-)")


def colours_come_from_theme_variables() -> list[Problem]:
    """Both themes, always: colours are --th-* variables, defined once, never hard-coded."""
    problems: list[Problem] = []
    for path in files("web/src", (".css", ".ts", ".tsx")):
        for number, line in lines(path):
            if COLOUR.search(line) and "--th-" not in line.split(":", 1)[0]:
                problems.append((where(path, number), "hard-coded colour; use a --th-* variable"))
    return problems


def thread_ids_are_meaningful() -> list[Problem]:
    """Thread IDs are release, incident or change IDs, never random UUIDs."""
    problems: list[Problem] = []
    for path in files("services/agents/src", (".py",)):
        for number, line in lines(path):
            if "uuid4" in line:
                problems.append(
                    (where(path, number), "uuid4 in agent code; thread IDs must be meaningful")
                )
    return problems


CHECKS: tuple[Callable[[], list[Problem]], ...] = (
    brief_is_loaded,
    model_calls_go_through_llm,
    one_codebase_two_processes,
    history_is_append_only,
    colours_come_from_theme_variables,
    thread_ids_are_meaningful,
)


def main() -> int:
    failed = 0
    for check in CHECKS:
        problems = check()
        if not problems:
            continue
        failed += len(problems)
        rule = (check.__doc__ or check.__name__).strip().splitlines()[0]
        print(f"\n{check.__name__}: {rule}")
        for place, what in problems:
            print(f"  {place}: {what}")
    if failed:
        print(f"\n{failed} design guardrail problem(s). See docs/team-hub-brief.md and CLAUDE.md.")
        return 1
    print("Design guardrails: all checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
