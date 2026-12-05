from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TEAMHUB_", env_file=".env", extra="ignore")

    env: str = "local"
    database_url: str | None = None  # None = in-memory stores (local/dev/tests)
    opensearch_url: str | None = None
    bedrock_model_id: str | None = None
    aws_region: str = "us-east-1"
    demo_data: bool = True  # seed made-up cards for one team; only honoured when env == "local"
    # Apply migrations/*.sql at API start-up. Fine locally; production runs them as a deploy step.
    auto_migrate: bool = True
    migrations_dir: str = "migrations"
    # Who approves a real-world action asked for on the canvas when the card has no owner. Who
    # approves which review type is an open decision; keep it in config until it is settled.
    default_approver: str = "release-manager"


@lru_cache
def get_settings() -> Settings:
    return Settings()
