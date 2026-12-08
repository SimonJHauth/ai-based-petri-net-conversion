from pathlib import Path

import pytest

from src.config import LLMConfig
from src.convert.converter import Conversation, extract_xml, system_prompt, task_prompt
from src.convert.llm_client import ScriptedClient
from src.preprocess import load_ir

ROOT = Path(__file__).resolve().parent.parent
LOAN = ROOT / "benchmark-set/LoanApplication.json"


@pytest.fixture
def net():
    return load_ir(LOAN)


@pytest.mark.parametrize("target", ["bpmn", "yawl"])
def test_system_prompt_is_complete(target):
    prompt = system_prompt(target)
    assert "{{" not in prompt  # alle Platzhalter ersetzt
    assert "## Input format" in prompt
    assert "Output only the XML document" in prompt


def test_yawl_prompt_forbids_or_constructs():
    prompt = system_prompt("yawl")
    assert "Do not use OR joins" in prompt
    assert "cancellation regions" in prompt


def test_task_prompt_contains_ir_without_mapping(net):
    prompt = task_prompt("bpmn", net)
    assert "into BPMN 2.0." in prompt
    assert net.to_llm_json() in prompt
    assert "id_map" not in prompt
    # Original-IDs der Elemente (hier: die der Startstelle) erscheinen nicht im Prompt
    assert f'"{net.id_map[net.start]}"' not in prompt


@pytest.mark.parametrize(
    "text, expected",
    [
        ("<a/>", ("<a/>", True)),
        ("  <a/>\n", ("<a/>", True)),
        ("```xml\n<a/>\n```", ("<a/>", False)),
        ("```\n<a/>```", ("<a/>", False)),
        ("Here is the model:\n<a/>", ("Here is the model:\n<a/>", True)),
    ],
)
def test_extract_xml(text, expected):
    assert extract_xml(text) == expected


def test_conversation_with_refinement(net):
    client = ScriptedClient(LLMConfig(provider="scripted"), ["```xml\n<broken>\n```", "<fixed/>"])
    conv = Conversation(client, "yawl", net)

    first = conv.generate()
    assert first.xml == "<broken>" and first.only_xml is False

    second = conv.refine(["Zeile 1: Tag nicht geschlossen"])
    assert second.xml == "<fixed/>" and second.only_xml is True

    # Im zweiten Aufruf sieht das LLM seine vorige Antwort und die Fehlermeldung
    system, messages = client.calls[1]
    assert system == system_prompt("yawl")
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[1]["content"] == "```xml\n<broken>\n```"
    assert "- Zeile 1: Tag nicht geschlossen" in messages[2]["content"]
    assert len(conv.attempts) == 2


def test_conversation_order_is_enforced(net):
    conv = Conversation(ScriptedClient(LLMConfig(), ["<a/>", "<b/>"]), "bpmn", net)
    with pytest.raises(RuntimeError):
        conv.refine(["x"])
    conv.generate()
    with pytest.raises(RuntimeError):
        conv.generate()
