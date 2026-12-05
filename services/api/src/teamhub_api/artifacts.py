"""Where prod validation artifacts (screenshots, traces, reports) live: S3, reached only through
short-lived presigned URLs that the API signs with its ECS task role.

The machine that runs the suite asks the API for upload URLs, PUTs each file straight to S3, then
posts the result with the S3 keys. The hub stores only keys; a card links to
``/v1/validation/artifacts?key=...``, which redirects to a fresh presigned GET each time.
"""

from datetime import UTC, datetime, timedelta
from typing import Protocol

from teamhub_shared.config import Settings, get_settings


class ArtifactStore(Protocol):
    def presign_put(self, key: str, content_type: str, size: int) -> tuple[str, dict[str, str]]:
        """URL and the exact headers the PUT must send."""
        ...

    def presign_get(self, key: str) -> str: ...


class S3ArtifactStore:
    """Signs with the default credential chain (the ECS task role in AWS). Needs ``[aws]``."""

    def __init__(self, settings: Settings) -> None:
        import boto3  # noqa: PLC0415 - optional dependency
        from botocore.config import Config  # noqa: PLC0415

        assert settings.validation_artifacts_bucket
        self.bucket = settings.validation_artifacts_bucket
        self.kms_key_id = settings.validation_artifacts_kms_key_id
        self.put_ttl = settings.validation_upload_ttl_seconds
        self.get_ttl = settings.validation_download_ttl_seconds
        self.client = boto3.client(
            "s3", region_name=settings.aws_region, config=Config(signature_version="s3v4")
        )

    def presign_put(self, key: str, content_type: str, size: int) -> tuple[str, dict[str, str]]:
        params: dict = {
            "Bucket": self.bucket,
            "Key": key,
            "ContentType": content_type,
            "ContentLength": size,
            "ServerSideEncryption": "aws:kms",
        }
        headers = {"Content-Type": content_type, "x-amz-server-side-encryption": "aws:kms"}
        if self.kms_key_id:
            params["SSEKMSKeyId"] = self.kms_key_id
            headers["x-amz-server-side-encryption-aws-kms-key-id"] = self.kms_key_id
        url = self.client.generate_presigned_url(
            "put_object", Params=params, ExpiresIn=self.put_ttl, HttpMethod="PUT"
        )
        return url, headers

    def presign_get(self, key: str) -> str:
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=self.get_ttl
        )


class FakeArtifactStore:
    """Local runs and tests: URLs that look real and go nowhere."""

    base = "https://artifacts.local.test"

    def presign_put(self, key: str, content_type: str, size: int) -> tuple[str, dict[str, str]]:
        return f"{self.base}/{key}?op=put", {"Content-Type": content_type}

    def presign_get(self, key: str) -> str:
        return f"{self.base}/{key}?op=get"


_store: ArtifactStore | None = None


def get_artifacts() -> ArtifactStore | None:
    """None when no bucket is configured outside local runs: uploads are then refused."""
    global _store
    if _store is None:
        settings = get_settings()
        if settings.validation_artifacts_bucket:
            _store = S3ArtifactStore(settings)
        elif settings.env == "local":
            _store = FakeArtifactStore()
    return _store


def set_artifacts(store: ArtifactStore | None) -> None:
    global _store
    _store = store


def upload_expiry(settings: Settings) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=settings.validation_upload_ttl_seconds)
