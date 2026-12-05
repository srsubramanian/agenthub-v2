---
paths:
  - "services/agents/**"
  - "packages/shared/src/teamhub_shared/connectors/**"
  - "packages/shared/src/teamhub_shared/audit.py"
---
# Agent safety rules (non-negotiable)

- **Read-only by default.** Connectors expose read methods only. A method that changes external state
  (send, post, page, hold release, rollback, transition ticket) must not exist on a connector used by
  an agent node directly.
- **State changes go through a Review.** The agent drafts the action, calls LangGraph `interrupt()`
  with a `ReviewRequest` (named approver, action, draft, response schema), and only acts after the
  resumed `Command` carries an approval. Rejections and edits are recorded.
- **Audit**: call `audit.record(...)` for every read of a system of record, every conclusion that
  becomes a card, and every proposal. Include `thread_id` and the agent identity.
- **Thread IDs** are the release ID, incident ID or change ticket. Never `uuid4()` for a thread.
- **Cards** must set `why` (one line, human readable) and `urgency` (0-100). At most one card per
  agent per thread at urgency >= 80.
- **No sensitive data**: never place PAN, CVV, tokens, passwords or customer PII on a card, inbox
  item, memory entry or log line. Redact before writing.
- **Models**: through `teamhub_shared.llm` only; model IDs from config. The Anthropic API is for
  local testing only (refused outside `TEAMHUB_ENV=local`). Prompts live in `prompts/` files, not inline f-strings
  over raw user input.
- Every new agent ships with an eval in `services/agents/evals/`.
