#!/usr/bin/env bash
# PostToolUse hook: format the file Claude just edited. Never blocks; formatting failures are ignored.
set -u
input="$(cat)"
file="$(printf '%s' "$input" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("file_path",""))' 2>/dev/null)"
[ -z "$file" ] || [ ! -f "$file" ] && exit 0
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0

case "$file" in
  */web/src/api/generated/*) exit 0 ;;
  *.py)
    uv run --quiet ruff format "$file" >/dev/null 2>&1
    uv run --quiet ruff check --fix --quiet "$file" >/dev/null 2>&1 ;;
  *.ts|*.tsx|*.css|*.json)
    case "$file" in
      */web/*) (cd web && npx --no-install prettier --write "$file" >/dev/null 2>&1) ;;
    esac ;;
esac
exit 0
