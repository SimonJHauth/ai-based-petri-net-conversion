"""Austauschbare LLM-Schnittstelle.

Der restliche Code kennt nur `LLMClient.complete(system, messages)` und `LLMResponse`.
Ein neuer Anbieter wird angebunden, indem man eine Unterklasse von `LLMClient` schreibt und
sie in `PROVIDERS` einträgt. Welcher Anbieter genutzt wird, steht in config.yaml (`llm.provider`).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypedDict

from src.config import LLMConfig


class Message(TypedDict):
    role: Literal["user", "assistant"]
    content: str


@dataclass
class LLMResponse:
    text: str
    tokens_input: int
    tokens_output: int
    # Modell, das tatsächlich geantwortet hat (kann bei serverseitigem Fallback abweichen).
    model: str
    stop_reason: str | None
    duration_s: float


class LLMError(RuntimeError):
    """Der Aufruf ist fehlgeschlagen (Netzwerk, Authentifizierung, ungültige Anfrage …)."""


class LLMRefusal(LLMError):
    """Das Modell hat die Anfrage abgelehnt."""


class LLMClient(ABC):
    def __init__(self, config: LLMConfig):
        self.config = config

    @abstractmethod
    def complete(self, system: str, messages: list[Message]) -> LLMResponse:
        """Schickt Systemprompt und Gesprächsverlauf an das LLM und gibt die Antwort zurück."""


class AnthropicClient(LLMClient):
    """Claude über das offizielle `anthropic`-SDK. Schlüssel: ANTHROPIC_API_KEY (oder `ant auth login`)."""

    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        import anthropic  # erst hier, damit andere Anbieter das Paket nicht brauchen

        self._anthropic = anthropic
        self._client = anthropic.Anthropic(timeout=config.timeout_s)

    def complete(self, system: str, messages: list[Message]) -> LLMResponse:
        kwargs = dict(
            model=self.config.model,
            max_tokens=self.config.max_tokens,
            system=system,
            messages=messages,
        )
        if self.config.effort:
            kwargs["output_config"] = {"effort": self.config.effort}
        if self.config.temperature is not None:
            # Das SDK bietet den Parameter nicht mehr an; aktuelle Modelle antworten mit HTTP 400.
            kwargs["extra_body"] = {"temperature": self.config.temperature}

        start = time.perf_counter()
        try:
            # Streaming, damit große max_tokens nicht in einen HTTP-Timeout laufen.
            if self.config.refusal_fallback:
                stream = self._client.beta.messages.stream(
                    **kwargs, betas=[self.FALLBACK_BETA], fallbacks="default"
                )
            else:
                stream = self._client.messages.stream(**kwargs)
            with stream as s:
                message = s.get_final_message()
        except self._anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic-API meldet {e.status_code}: {e.message}") from e
        except self._anthropic.APIConnectionError as e:
            raise LLMError(f"Keine Verbindung zur Anthropic-API: {e}") from e
        duration = time.perf_counter() - start

        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            raise LLMRefusal(f"Anfrage abgelehnt: {getattr(details, 'category', None)}")

        usage = message.usage
        tokens_input = (
            usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0)
        )
        return LLMResponse(
            text="".join(block.text for block in message.content if block.type == "text"),
            tokens_input=tokens_input,
            tokens_output=usage.output_tokens,
            model=message.model,
            stop_reason=message.stop_reason,
            duration_s=duration,
        )


class OpenAIClient(LLMClient):
    """OpenAI über das offizielle `openai`-SDK (Chat Completions). Schlüssel: OPENAI_API_KEY.

    Mit `llm.base_url` lassen sich auch andere Anbieter mit OpenAI-kompatibler Schnittstelle
    ansprechen (z. B. ein lokales Ollama).
    """

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        import openai  # erst hier, damit andere Anbieter das Paket nicht brauchen

        self._openai = openai
        self._client = openai.OpenAI(base_url=config.base_url, timeout=config.timeout_s)

    def complete(self, system: str, messages: list[Message]) -> LLMResponse:
        kwargs = dict(
            model=self.config.model,
            # max_completion_tokens zählt die Denk-Tokens mit; max_tokens lehnen Reasoning-Modelle ab.
            max_completion_tokens=self.config.max_tokens,
            messages=[{"role": "system", "content": system}, *messages],
        )
        if self.config.effort:
            kwargs["reasoning_effort"] = self.config.effort
        if self.config.temperature is not None:
            kwargs["temperature"] = self.config.temperature

        start = time.perf_counter()
        try:
            completion = self._client.chat.completions.create(**kwargs)
        except self._openai.APIStatusError as e:
            raise LLMError(f"OpenAI-API meldet {e.status_code}: {e.message}") from e
        except self._openai.APIConnectionError as e:
            raise LLMError(f"Keine Verbindung zur OpenAI-API: {e}") from e
        duration = time.perf_counter() - start

        choice = completion.choices[0]
        if choice.message.refusal or choice.finish_reason == "content_filter":
            raise LLMRefusal(f"Anfrage abgelehnt: {choice.message.refusal or choice.finish_reason}")

        usage = completion.usage
        return LLMResponse(
            text=choice.message.content or "",
            tokens_input=usage.prompt_tokens if usage else 0,
            tokens_output=usage.completion_tokens if usage else 0,
            model=completion.model,
            stop_reason=choice.finish_reason,
            duration_s=duration,
        )


class ScriptedClient(LLMClient):
    """Gibt vorher festgelegte Antworten zurück, für Tests ohne API-Aufruf.

    Merkt sich alle Aufrufe in `calls`, damit Tests die Prompts prüfen können.
    """

    def __init__(self, config: LLMConfig, responses: list[str] | None = None):
        super().__init__(config)
        self.responses = list(responses or [])
        self.calls: list[tuple[str, list[Message]]] = []

    def complete(self, system: str, messages: list[Message]) -> LLMResponse:
        self.calls.append((system, [dict(m) for m in messages]))
        if not self.responses:
            raise LLMError("ScriptedClient: keine Antworten mehr vorhanden")
        text = self.responses.pop(0)
        prompt_chars = len(system) + sum(len(m["content"]) for m in messages)
        return LLMResponse(
            text=text,
            tokens_input=prompt_chars // 4,
            tokens_output=len(text) // 4,
            model=f"scripted:{self.config.model}",
            stop_reason="end_turn",
            duration_s=0.0,
        )


PROVIDERS: dict[str, Callable[[LLMConfig], LLMClient]] = {
    "anthropic": AnthropicClient,
    "openai": OpenAIClient,
    "scripted": ScriptedClient,
}


def create_client(config: LLMConfig) -> LLMClient:
    if config.provider not in PROVIDERS:
        raise ValueError(f"Unbekannter LLM-Anbieter {config.provider!r}; verfügbar: {sorted(PROVIDERS)}")
    return PROVIDERS[config.provider](config)
