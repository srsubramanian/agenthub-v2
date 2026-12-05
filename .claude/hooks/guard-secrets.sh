#!/usr/bin/env bash
# PreToolUse hook for Bash: block commands that would read or leak secrets.
# Exit 2 blocks the command and shows the reason to Claude.
set -u
input="$(cat)"
cmd="$(printf '%s' "$input" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("command",""))' 2>/dev/null)"
[ -z "$cmd" ] && exit 0

block() { echo "guard-secrets: blocked: $1" >&2; exit 2; }

# Reading env files or key material
if printf '%s' "$cmd" | grep -Eq '(^|[[:space:]/])\.env(\.[A-Za-z0-9_-]+)?([[:space:]]|$)' \
   && ! printf '%s' "$cmd" | grep -q '\.env\.example'; then
  block "commands may not touch .env files (use .env.example)"
fi
printf '%s' "$cmd" | grep -Eq '\.(pem|p8|p12|pfx|key)([[:space:]]|$)' && block "private key material"
printf '%s' "$cmd" | grep -Eq '(~|\$HOME)/\.(aws|ssh|snowflake)' && block "credential folders"

# Dumping the environment
printf '%s' "$cmd" | grep -Eq '(^|[;&|[:space:]])(printenv|env)([[:space:]]*($|[;&|]))' && block "dumping environment variables"
printf '%s' "$cmd" | grep -Eq 'echo[[:space:]]+.*\$\{?[A-Z_]*(TOKEN|SECRET|PASSWORD|PAT|KEY)' && block "printing a secret variable"

# Production credentials and state changes
printf '%s' "$cmd" | grep -Eiq -- '--profile[= ]+[^ ]*prod' && block "production AWS profile"
printf '%s' "$cmd" | grep -Eq 'aws[[:space:]]+secretsmanager[[:space:]]+get-secret-value' && block "reading secrets manager"

# Committing secrets
if printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+add' && printf '%s' "$cmd" | grep -Eq '\.env|\.pem|credentials'; then
  block "staging a secrets file"
fi
exit 0
