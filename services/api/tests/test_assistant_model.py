"""The canvas assistant on Claude: ops come back as JSON strings, failures fall back to rules."""

from pydantic import SecretStr
from teamhub_api.assistant.models import (
    ClaudeEditModel,
    RuleEditModel,
    choose_model,
    decode_ops,
)
from teamhub_shared.config import Settings
from teamhub_shared.llm import LLMError


class FakeLLM:
    name = "fake:claude"

    def __init__(self, answer=None, error=False):
        self.answer = answer
        self.error = error

    async def ajson(self, system, user, schema):
        assert schema["additionalProperties"] is False
        if self.error:
            raise LLMError("down")
        return self.answer


async def test_ops_strings_are_decoded():
    op = '{"op": "hide_card", "card_id": "card_1"}'
    model = ClaudeEditModel(FakeLLM({"summary": "Hid it.", "ops": [op]}))
    out = await model.propose({"request": "hide it", "cards": []})
    assert out == {"summary": "Hid it.", "ops": [{"op": "hide_card", "card_id": "card_1"}]}


def test_unparseable_op_is_kept_for_the_server_to_reject():
    (bad,) = decode_ops(["{not json"])
    assert bad["op"] == "unparseable"


async def test_failure_falls_back_to_rules():
    model = ClaudeEditModel(FakeLLM(error=True))
    out = await model.propose({"request": "help", "cards": [], "selection": None})
    assert "model unavailable" in out["model"]


def test_choose_model_follows_settings(monkeypatch, tmp_path):
    for var in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))  # no `ant auth login` sign-in
    off = Settings(_env_file=None, anthropic_api_key=None, bedrock_model_id=None)
    assert isinstance(choose_model(off), RuleEditModel)
    on = Settings(_env_file=None, anthropic_api_key=SecretStr("k"), bedrock_model_id=None)
    assert choose_model(on).name == "anthropic:claude-opus-5-5"
