from types import SimpleNamespace

import pytest

from src.config import ROOT, LLMConfig, load_config
from src.convert.llm_client import (
    AnthropicClient,
    LLMRefusal,
    PROVIDERS,
    OpenAIClient,
    ScriptedClient,
    create_client,
)


def test_config_file_loads():
    config = load_config()
    assert config.llm.provider in PROVIDERS  # Anbieter ist frei wählbar, muss aber registriert sein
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


def fake_completion(content="<definitions/>", finish_reason="stop", refusal=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content=content, refusal=refusal), finish_reason=finish_reason
        )],
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=50),
        model="gpt-test-2026",
    )


@pytest.fixture
def openai_client(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    def make(completion=None, **config):
        client = OpenAIClient(LLMConfig(provider="openai", model="gpt-test", **config))
        calls = []

        def create(**kwargs):
            calls.append(kwargs)
            return completion or fake_completion()

        client._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        return client, calls

    return make


def test_openai_request_and_response(openai_client):
    client, calls = openai_client(effort="low", max_tokens=16000)
    response = client.complete("sys", [{"role": "user", "content": "IR"}])
    assert calls == [{
        "model": "gpt-test",
        "max_completion_tokens": 16000,
        "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "IR"}],
        "reasoning_effort": "low",
    }]
    assert response.text == "<definitions/>"
    assert (response.tokens_input, response.tokens_output) == (120, 50)
    assert response.model == "gpt-test-2026" and response.stop_reason == "stop"


def test_openai_optional_parameters(openai_client):
    client, calls = openai_client(effort=None, temperature=0.0)
    client.complete("sys", [{"role": "user", "content": "IR"}])
    assert "reasoning_effort" not in calls[0] and calls[0]["temperature"] == 0.0


def test_openai_refusal(openai_client):
    client, _ = openai_client(completion=fake_completion(content=None, refusal="I can't help"))
    with pytest.raises(LLMRefusal, match="can't help"):
        client.complete("sys", [{"role": "user", "content": "IR"}])


def test_openai_provider_is_registered(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    assert isinstance(create_client(LLMConfig(provider="openai")), OpenAIClient)
