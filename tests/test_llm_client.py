from types import SimpleNamespace

import pytest

from src.config import ROOT, LLMConfig, load_config
from src.convert.llm_client import (
    AnthropicClient,
    LLMRefusal,
    ScriptedClient,
    create_client,
)


def test_config_file_loads():
    config = load_config()
    assert config.llm.provider == "anthropic"
    assert config.paths.benchmark_json == ROOT / "benchmark-set"


def test_unknown_provider():
    with pytest.raises(ValueError, match="Unbekannter LLM-Anbieter"):
        create_client(LLMConfig(provider="gibtsnicht"))


def test_scripted_client_records_calls():
    client = create_client(LLMConfig(provider="scripted"))
    assert isinstance(client, ScriptedClient)
    client.responses = ["<xml/>"]
    response = client.complete("sys", [{"role": "user", "content": "hallo"}])
    assert response.text == "<xml/>"
    assert client.calls == [("sys", [{"role": "user", "content": "hallo"}])]


class FakeStream:
    """Ersetzt `client.messages.stream(...)` des SDK und merkt sich die Argumente."""

    def __init__(self, message):
        self.message = message
        self.kwargs = None

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


def fake_message(stop_reason="end_turn", text="<definitions/>"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(
            input_tokens=100, cache_creation_input_tokens=20, cache_read_input_tokens=None, output_tokens=50
        ),
        model="claude-opus-5-5",
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category="cyber"),
    )


@pytest.fixture
def anthropic_client(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    def make(message=None, **config):
        client = AnthropicClient(LLMConfig(**config))
        stream = FakeStream(message or fake_message())
        client._client = SimpleNamespace(
            messages=SimpleNamespace(stream=stream),
            beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)),
        )
        return client, stream

    return make


def test_anthropic_request_and_response(anthropic_client):
    client, stream = anthropic_client(refusal_fallback=False, effort="high")
    response = client.complete("sys", [{"role": "user", "content": "IR"}])
    assert stream.kwargs == {
        "model": "claude-opus-5-5",
        "max_tokens": 64000,
        "system": "sys",
        "messages": [{"role": "user", "content": "IR"}],
        "output_config": {"effort": "high"},
    }
    assert response.text == "<definitions/>"  # Thinking-Blöcke werden ignoriert
    assert response.tokens_input == 120 and response.tokens_output == 50
    assert response.model == "claude-opus-5-5"


def test_anthropic_fallback_and_temperature(anthropic_client):
    client, stream = anthropic_client(refusal_fallback=True, temperature=0.0, effort=None)
    client.complete("sys", [{"role": "user", "content": "IR"}])
    assert stream.kwargs["fallbacks"] == "default"
    assert stream.kwargs["betas"] == [AnthropicClient.FALLBACK_BETA]
    assert stream.kwargs["extra_body"] == {"temperature": 0.0}
    assert "output_config" not in stream.kwargs


def test_anthropic_refusal(anthropic_client):
    client, _ = anthropic_client(message=fake_message(stop_reason="refusal"))
    with pytest.raises(LLMRefusal, match="cyber"):
        client.complete("sys", [{"role": "user", "content": "IR"}])
