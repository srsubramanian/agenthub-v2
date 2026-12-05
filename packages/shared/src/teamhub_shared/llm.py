"""Claude for the API and the agents: Anthropic API locally, Amazon Bedrock in production.

One code path for both. :func:`make_llm` picks the provider from settings and returns a
:class:`ClaudeJSON` built on the official Anthropic SDK (``Anthropic`` locally,
``AnthropicBedrockMantle`` on Bedrock), or ``None`` when no model is configured. Callers keep their
deterministic rules as the fallback, so the hub works offline and in tests.

Provider choice (``TEAMHUB_MODEL_PROVIDER``):

- ``auto`` (default): Bedrock when ``TEAMHUB_BEDROCK_MODEL_ID`` is set; otherwise, with
  ``TEAMHUB_ENV=local``, the Anthropic API when ``ANTHROPIC_API_KEY`` is set or you signed in with
  ``ant auth login``; otherwise no model.
- ``bedrock``: Bedrock, needs ``TEAMHUB_BEDROCK_MODEL_ID``.
- ``anthropic``: the Anthropic API. Local only: refused when ``TEAMHUB_ENV`` is not ``local``.
- ``none``: no model; rules only.

The model only ever writes words or proposes changes. Callers validate what comes back.
"""

import json
import logging
import os
from pathlib import Path
from typing import Any

from teamhub_shared.config import Settings

log = logging.getLogger(__name__)

# Server-side refusal fallbacks (Claude API only; Bedrock does not offer them).
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """The model call failed or returned something unusable. Callers fall back to rules."""


class ClaudeJSON:
    """Ask Claude for one JSON object matching a schema (structured outputs)."""

    def __init__(
        self,
        *,
        name: str,
        model: str,
        client: Any,
        aclient: Any,
        effort: str = "medium",
        fallbacks: bool = False,
        max_tokens: int = 8000,
    ) -> None:
        self.name = name
        self.model = model
        self.client = client
        self.aclient = aclient
        self.effort = effort
        self.fallbacks = fallbacks
        self.max_tokens = max_tokens

    def _request(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        return {
            "model": self.model,
            "max_tokens": self.max_tokens,
            # The system prompt is the stable prefix: cache it.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": schema},
            },
        }

    @staticmethod
    def _parse(response: Any) -> dict[str, Any]:
        if response.stop_reason == "refusal":
            raise LLMError("the model declined this request")
        if response.stop_reason == "max_tokens":
            raise LLMError("the model ran out of tokens before finishing")
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError("the model returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise LLMError("the model returned JSON that is not an object")
        return data

    def json(
        self, system: str, user: str, schema: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        req = self._request(system, user, schema)
        client = self.client
        try:
            if timeout is not None:
                # A hard limit for this one request: no retries, which would each get the limit.
                client = client.with_options(timeout=timeout, max_retries=0)
            if self.fallbacks:
                response = client.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **req
                )
            else:
                response = client.messages.create(**req)
        except Exception as exc:  # SDK errors, network, auth: all mean "use the rules"
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        return self._parse(response)

    async def ajson(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        req = self._request(system, user, schema)
        try:
            if self.fallbacks:
                response = await self.aclient.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **req
                )
            else:
                response = await self.aclient.messages.create(**req)
        except Exception as exc:
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        return self._parse(response)


def has_sdk_sign_in() -> bool:
    """True when the Anthropic SDK has credentials without an API key: an ``ant auth login``
    profile on disk, or ``ANTHROPIC_AUTH_TOKEN`` / ``ANTHROPIC_PROFILE`` in the environment.

    Reads the SDK's own variables, not Team Hub settings, because the SDK resolves them itself.
    """
    if os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_PROFILE"):
        return True
    config_dir = os.environ.get("ANTHROPIC_CONFIG_DIR") or Path.home() / ".config" / "anthropic"
    return any(Path(config_dir).glob("credentials/*.json"))


def provider(settings: Settings) -> str:
    """Which provider these settings select: ``anthropic``, ``bedrock`` or ``none``."""
    choice = settings.model_provider
    has_key = bool(settings.anthropic_api_key and settings.anthropic_api_key.get_secret_value())
    if choice == "auto":
        if settings.bedrock_model_id:
            choice = "bedrock"
        elif settings.env == "local" and (has_key or has_sdk_sign_in()):
            choice = "anthropic"
        else:
            choice = "none"
    if choice == "anthropic" and settings.env != "local":
        log.warning("the Anthropic API is for local testing only; TEAMHUB_ENV=%s", settings.env)
        return "none"
    if choice == "bedrock" and not settings.bedrock_model_id:
        log.warning("TEAMHUB_MODEL_PROVIDER=bedrock but TEAMHUB_BEDROCK_MODEL_ID is not set")
        return "none"
    return choice


def make_llm(settings: Settings) -> ClaudeJSON | None:
    """A Claude client for these settings, or ``None`` (callers then use their rules)."""
    import anthropic  # noqa: PLC0415 - keep import cost off the no-model path

    chosen = provider(settings)
    if chosen == "anthropic":
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        # No key: the zero-argument client uses the `ant auth login` sign-in (or
        # ANTHROPIC_AUTH_TOKEN). A key in .env, when set, wins over the sign-in.
        kwargs = {"api_key": key} if key else {}
        return ClaudeJSON(
            name=f"anthropic:{settings.anthropic_model}",
            model=settings.anthropic_model,
            client=anthropic.Anthropic(**kwargs),
            aclient=anthropic.AsyncAnthropic(**kwargs),
            effort=settings.model_effort,
            fallbacks=True,
        )
    if chosen == "bedrock":
        try:
            client = anthropic.AnthropicBedrockMantle(aws_region=settings.aws_region)
            aclient = anthropic.AsyncAnthropicBedrockMantle(aws_region=settings.aws_region)
        except ImportError:
            log.warning("Bedrock needs the [aws] extra (anthropic[bedrock]); using rules")
            return None
        return ClaudeJSON(
            name=f"bedrock:{settings.bedrock_model_id}",
            model=str(settings.bedrock_model_id),
            client=client,
            aclient=aclient,
            effort=settings.model_effort,
        )
    return None
