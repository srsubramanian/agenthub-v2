# Infra notes

- **One image, two ECS services**: `api` (always on, behind the ALB) and `worker` (long-running,
  retries, its own IAM role with read access to pipelines, tickets, Snowflake and observability).
  The API task role never gets those read permissions.
- **EventBridge** rules and schedules start agent runs (ticket updated, pipeline event, alert fired,
  08:00 briefing). Each rule targets the worker with `--agent <name> --thread-id <release/incident id>`.
- **Aurora PostgreSQL**: cards, inbox items, LangGraph checkpoints, Postgres Store (long-term memory),
  audit log. **OpenSearch**: search over the brain.
- **Bedrock** for models; model IDs come from config, never hardcoded.

IaC is not chosen yet (CDK vs Terraform); add it here when decided.
