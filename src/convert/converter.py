"""Stufe 2: LLM-Konvertierung der IR nach BPMN 2.0 bzw. YAWL.

Hier steht bewusst keine Übersetzungslogik: Der Code baut nur das Prompt zusammen, ruft das LLM
auf und nimmt das XML entgegen. Die Übersetzung selbst leistet das LLM (siehe CLAUDE.md, Abschnitt 4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from src.convert.llm_client import LLMClient, LLMResponse, Message
from src.ir import Net

Target = Literal["bpmn", "yawl"]
TARGET_NAMES: dict[str, str] = {"bpmn": "BPMN 2.0", "yawl": "YAWL 4.0"}

PROMPT_DIR = Path(__file__).parent / "prompts"


def _prompt(name: str) -> str:
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


def system_prompt(target: Target) -> str:
    return _prompt(target).replace("{{IR_FORMAT}}", _prompt("ir_format"))


def task_prompt(target: Target, net: Net, include_extras: bool = False) -> str:
    return (
        _prompt("task")
        .replace("{{TARGET}}", TARGET_NAMES[target])
        .replace("{{IR}}", net.to_llm_json(include_extras))
    )


def refinement_prompt(errors: list[str]) -> str:
    return _prompt("refinement").replace("{{ERRORS}}", "\n".join(f"- {e}" for e in errors))


_FENCE = re.compile(r"```[a-zA-Z]*\s*\n(.*?)\n?```", re.DOTALL)


def extract_xml(text: str) -> tuple[str, bool]:
    """Holt das XML aus der Antwort.

    Steht die Antwort komplett in einem Markdown-Codeblock, wird nur dessen Inhalt genommen.
    Sonst bleibt der Text unverändert; zusätzlicher Erklärtext fällt dann bei der Prüfung auf
    Wohlgeformtheit auf. Der zweite Rückgabewert sagt, ob das LLM die Vorgabe "nur XML" erfüllt hat.
    """
    stripped = text.strip()
    match = _FENCE.fullmatch(stripped)
    if match:
        return match.group(1).strip(), False
    return stripped, True


@dataclass
class Attempt:
    """Eine Antwort des LLMs (erste Erzeugung oder eine Refinement-Runde)."""

    xml: str
    only_xml: bool
    response: LLMResponse


@dataclass
class Conversation:
    """Gespräch mit dem LLM für ein Modell und eine Zielsprache.

    Refinement-Runden laufen im selben Gespräch: Das LLM sieht seine vorige Antwort und die
    Fehlermeldungen dazu.
    """

    client: LLMClient
    target: Target
    net: Net
    include_extras: bool = False
    system: str = field(init=False)
    messages: list[Message] = field(init=False)
    attempts: list[Attempt] = field(init=False, default_factory=list)

    def __post_init__(self) -> None:
        self.system = system_prompt(self.target)
        self.messages = [
            {"role": "user", "content": task_prompt(self.target, self.net, self.include_extras)}
        ]

    def generate(self) -> Attempt:
        """Erste Erzeugung."""
        if self.attempts:
            raise RuntimeError("generate() wurde schon aufgerufen; für weitere Runden refine() nutzen")
        return self._ask()

    def refine(self, errors: list[str]) -> Attempt:
        """Gibt die Fehlermeldungen an das LLM zurück und lässt das XML neu erzeugen."""
        if not self.attempts:
            raise RuntimeError("refine() erst nach generate() aufrufen")
        self.messages.append({"role": "assistant", "content": self.attempts[-1].response.text})
        self.messages.append({"role": "user", "content": refinement_prompt(errors)})
        return self._ask()

    def _ask(self) -> Attempt:
        response = self.client.complete(self.system, self.messages)
        xml, only_xml = extract_xml(response.text)
        attempt = Attempt(xml=xml, only_xml=only_xml, response=response)
        self.attempts.append(attempt)
        return attempt
