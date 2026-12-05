#!/usr/bin/env bash
# Stop hook: before Claude finishes a turn, run the design guardrail checks
# (tools/check_guardrails.py, from docs/team-hub-brief.md). Exit 2 sends the problems back to
# Claude so it fixes them before stopping. If Claude is already continuing because of this hook
# (stop_hook_active), let it stop, so a check it cannot fix never loops; CI still fails the PR.
set -u
input="$(cat)"
active="$(printf '%s' "$input" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("stop_hook_active", False))' 2>/dev/null)"
[ "$active" = "True" ] && exit 0

out="$(python3 "${CLAUDE_PROJECT_DIR:-.}/tools/check_guardrails.py" 2>&1)" && exit 0
{
  echo "Design guardrails from docs/team-hub-brief.md are broken. Fix these before you finish,"
  echo "or stop and ask subra if the task really needs to break one:"
  printf '%s\n' "$out"
} >&2
exit 2
