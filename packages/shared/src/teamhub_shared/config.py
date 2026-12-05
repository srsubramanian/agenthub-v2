from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from teamhub_shared.models import ValidationSchedule


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TEAMHUB_", env_file=".env", extra="ignore")

    env: str = "local"
    database_url: str | None = None  # None = in-memory stores (local/dev/tests)
    opensearch_url: str | None = None
    # Claude (teamhub_shared.llm). auto = Bedrock when a model ID is set, else the Anthropic API
    # when ANTHROPIC_API_KEY is set and env is local, else no model (rules only). The Anthropic API
    # is for local testing only: it is refused outside env=local.
    model_provider: Literal["auto", "anthropic", "bedrock", "none"] = "auto"
    bedrock_model_id: str | None = None  # e.g. anthropic.claude-opus-5-5
    # Read from ANTHROPIC_API_KEY (no TEAMHUB_ prefix), in .env or the environment.
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    anthropic_model: str = "claude-opus-5-5"
    model_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    aws_region: str = "us-east-1"
    demo_data: bool = True  # seed made-up cards for one team; only honoured when env == "local"
    # Apply migrations/*.sql at API start-up. Fine locally; production runs them as a deploy step.
    auto_migrate: bool = True
    migrations_dir: str = "migrations"
    # Who approves which review (teamhub_shared.approvers, decided 2026-12-05): release holds go to
    # the release manager, rollbacks to the affected team's on-call lead, status-page updates to
    # the incident lead. The two on-call roles come from the on-call schedule first; these settings
    # name role holders the schedule doesn't. Config is the source of role holders for now
    # (decided 2026-12-05); moving them to a system such as ServiceNow groups is a later decision.
    release_manager: str | None = None
    on_call_leads: dict[str, str] = {}  # team -> handle, e.g. {"payments-core": "priya.n"}
    incident_leads: dict[str, str] = {}  # team -> handle
    # Stands in when nobody holds the role (the audit log marks it a fallback), and approves
    # actions with no decided route (paging) when the card has no owner.
    default_approver: str = "release-manager"
    # The investigate step's budget per run (docs/specialist-agents.md, section 2a). 0 calls = off.
    investigate_max_calls: int = 6
    investigate_seconds: float = 30.0
    # Team lead per team, e.g. {"payments-core": "priya.n"}. Told when someone claims a workstream
    # and can undo the claim. Who leads which team is an open decision, so it lives in config.
    team_leads: dict[str, str] = {}
    # Cards at or above this urgency break into every person's view, even outside their area.
    break_in_urgency: int = 85
    # Prod validation (docs/prod-validation.md). When the suite is expected to run, as JSON, e.g.
    # [{"team": "payments-core", "suite": "prod-validation", "times": ["07:00"],
    #   "timezone": "America/New_York"}]. Empty means no missed-run alerts.
    validation_schedules: list[ValidationSchedule] = []
    # Shared token the suite's reporter sends as "Authorization: Bearer ...". Unset = no check
    # (local only). Stand-in until the hub runner signs in with SSO.
    validation_ingest_token: SecretStr | None = None
    # S3 bucket for screenshots, traces and reports. The API signs short-lived URLs with its ECS
    # task role (default credential chain, no static keys); the machine never holds AWS credentials.
    # Unset = fake URLs, local only. Encryption and expiry are bucket settings (infra/README.md).
    validation_artifacts_bucket: str | None = None
    validation_artifacts_prefix: str = "prod-validation/"
    validation_artifacts_kms_key_id: str | None = None  # unset = the bucket's default key
    validation_upload_ttl_seconds: int = 900
    validation_download_ttl_seconds: int = 300
    # Hub runner (docs/hub-runner.md). Shared token a runner sends when it connects. Unset = no
    # check (local only). Stand-in until runners sign in with SSO device login.
    runner_token: SecretStr | None = None
    runner_request_ttl_seconds: int = 300
    runner_skills_dir: str = "runner-skills"  # versioned skill bundles + registry.json
    # Event layer (docs/event-layer.md). "local": the API's store is the queue and the worker pulls
    # from /v1/events/pull. "eventbridge": the API publishes to the bus; rules feed an SQS queue the
    # worker reads (events_queue_url). The pull endpoint only answers when env=local.
    event_bus: str = "local"
    event_bus_name: str = "teamhub"
    events_queue_url: str | None = None
    # Shared token adapters send as "Authorization: Bearer ..." to POST /v1/events. Unset = no
    # check (local only). Stand-in until adapters sign requests with IAM.
    events_ingest_token: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
