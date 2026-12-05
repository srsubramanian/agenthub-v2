from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from teamhub_shared.config import Settings
from teamhub_shared.llm import FALLBACK_BETA, ClaudeJSON, LLMError, make_llm, provider


def _settings(**kw) -> Settings:
    base = {"_env_file": None, "anthropic_api_key": None, "bedrock_model_id": None}
    return Settings(**{**base, **kw})


def _key(value: str = "test-key") -> dict:
    return {"anthropic_api_key": SecretStr(value)}


@pytest.fixture(autouse=True)
def _no_sign_in(monkeypatch, tmp_path):
    for var in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
    return tmp_path


def test_ant_sign_in_is_used_without_a_key(_no_sign_in):
    (_no_sign_in / "credentials").mkdir()
    (_no_sign_in / "credentials" / "default.json").write_text("{}")
    assert provider(_settings()) == "anthropic"
    assert provider(_settings(env="prod")) == "none"


def test_no_key_and_no_bedrock_means_rules_only():
    assert provider(_settings()) == "none"
    assert make_llm(_settings()) is None


def test_key_locally_picks_the_anthropic_api_with_the_latest_opus():
    llm = make_llm(_settings(**_key()))
    assert llm is not None
    assert llm.name == "anthropic:claude-opus-5-5"
    assert llm.fallbacks is True


def test_empty_key_from_env_example_is_treated_as_unset():
    assert provider(_settings(**_key(""))) == "none"


def test_anthropic_api_is_refused_outside_local():
    assert provider(_settings(env="prod", **_key())) == "none"
    assert provider(_settings(env="prod", model_provider="anthropic", **_key())) == "none"


def test_bedrock_wins_when_configured():
    s = _settings(bedrock_model_id="anthropic.claude-opus-5-5", **_key())
    assert provider(s) == "bedrock"
    llm = make_llm(s)
    assert llm is not None and llm.name == "bedrock:anthropic.claude-opus-5-5"
    assert llm.fallbacks is False  # server-side fallbacks are not offered on Bedrock


def test_none_turns_the_model_off():
    assert provider(_settings(model_provider="none", **_key())) == "none"


class _Messages:
    def __init__(self, response):
        self.response = response
        self.calls: list[dict] = []

    def create(self, **kw):
        self.calls.append(kw)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _response(text: str, stop: str = "end_turn"):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


def _llm(response, fallbacks=False):
    msgs = _Messages(response)
    client = SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs))
    return ClaudeJSON(
        name="t", model="claude-opus-5-5", client=client, aclient=None, fallbacks=fallbacks
    ), msgs


def test_json_sends_structured_output_and_parses():
    llm, msgs = _llm(_response('{"a": 1}'), fallbacks=True)
    assert llm.json("sys", "user", {"type": "object"}) == {"a": 1}
    (call,) = msgs.calls
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["output_config"]["effort"] == "medium"
    assert call["betas"] == [FALLBACK_BETA] and call["fallbacks"] == "default"
    assert "temperature" not in call and "thinking" not in call


@pytest.mark.parametrize(
    "response",
    [
        _response("", stop="refusal"),
        _response('{"a"', stop="max_tokens"),
        _response("not json"),
        _response("[1, 2]"),
        RuntimeError("network down"),
    ],
)
def test_failures_raise_llm_error(response):
    llm, _ = _llm(response)
    with pytest.raises(LLMError):
        llm.json("sys", "user", {"type": "object"})
