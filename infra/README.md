# Infra notes

- **One image, two ECS services**: `api` (always on, behind the ALB) and `worker` (long-running,
  retries, its own IAM role with read access to pipelines, tickets, Snowflake and observability).
  The API task role never gets those read permissions.
- **Event layer** (`docs/event-layer.md`): one EventBridge bus `teamhub`. The API publishes
  normalised events to it (source `teamhub.events`, detail-type = event type). One rule per route
  in `teamhub_agents.routing.event_patterns()` targets one SQS queue (with a dead-letter queue after
  5 receives); the worker service runs `worker --listen` and reads it
  (`TEAMHUB_EVENTS_QUEUE_URL`). API task role: `events:PutEvents` on the bus only. Worker task role:
  `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:ChangeMessageVisibility` on the queue. The worker
  service may run more than one task (a standard queue is fine): runs take a per-thread lock in
  Aurora and keep their results in `agent_outbox`. Set the queue's visibility timeout above the
  30-second thread wait plus the longest run (2 minutes is a safe start). Schedules (08:00 briefing, hourly release
  check) stay in EventBridge Scheduler and start `worker --agent <name> --team <team>`.
- **Aurora PostgreSQL**: cards, inbox items, LangGraph checkpoints, Postgres Store (long-term memory),
  audit log. **OpenSearch**: search over the brain.
- **Bedrock** for models (`AnthropicBedrockMantle`, `TEAMHUB_BEDROCK_MODEL_ID`); model IDs come from
  config, never hardcoded. Never set `ANTHROPIC_API_KEY` in a deployed environment.

IaC is not chosen yet (CDK vs Terraform); add it here when decided.

## Prod validation artifacts (S3)

Screenshots, traces and videos from the Playwright prod suite (`docs/prod-validation.md`). The
machine that runs the suite never holds AWS credentials: the API signs short-lived presigned URLs
with its **ECS task role** (default credential chain, no static keys).

- **Bucket**: private, Block Public Access on, default encryption SSE-KMS
  (`TEAMHUB_VALIDATION_ARTIFACTS_BUCKET`, optional `TEAMHUB_VALIDATION_ARTIFACTS_KMS_KEY_ID`).
- **Lifecycle**: expire objects under `prod-validation/` after 30 days (retention is still an open
  decision; 30 is a placeholder).
- **Bucket policy**: deny requests without TLS (`aws:SecureTransport = false`), and deny
  `s3:PutObject` without `s3:x-amz-server-side-encryption = aws:kms`. Presigned PUTs from the API
  always include that header.
- **API task role** needs only, scoped to `arn:aws:s3:::<bucket>/prod-validation/*`:
  `s3:PutObject` and `s3:GetObject`, plus `kms:GenerateDataKey` and `kms:Decrypt` on the bucket's
  key. A presigned URL can do no more than the role that signed it. The worker role needs none.
- **CORS**: not needed. Uploads come from the reporter (Node), and downloads are a browser
  redirect from `/v1/validation/artifacts`.
- **Missed runs**: an EventBridge schedule (for example every 30 minutes) calls
  `POST /v1/validation/check-missed?team=<team>` so a run that never reported shows up as a card.
  Expected run times come from `TEAMHUB_VALIDATION_SCHEDULES`.
