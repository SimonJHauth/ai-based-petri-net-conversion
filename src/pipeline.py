"""Ein Lauf der Pipeline: Netz -> IR -> LLM -> Prüfung, mit Self-Refinement.

Self-Refinement (Stufe 3): Ist das erzeugte XML nicht wohlgeformt oder nicht schema-valide,
gehen die Fehlermeldungen im selben Gespräch an das LLM zurück, und es erzeugt das Dokument neu.
Das wiederholt sich, bis das XML valide ist oder `max_iterations` Refinement-Runden erreicht sind.
Jede Runde wird mit Tokens, Fehlern und Laufzeit protokolliert.

Aufruf:
  python -m src.pipeline --input benchmark-set/LoanApplication.json --target bpmn
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from src.config import Config, load_config
from src.convert.converter import Conversation, Target
from src.convert.llm_client import LLMClient, LLMError, create_client
from src.ir import Net
from src.preprocess import load_ir
from src.validate.schema import validate

# stop_reason, mit dem Anthropic bzw. OpenAI eine am Token-Limit abgeschnittene Antwort melden
TRUNCATED = {"max_tokens", "length"}


@dataclass
class Round:
    """Eine Antwort des LLMs und ihr Prüfergebnis. Runde 0 ist die erste Erzeugung."""

    index: int
    well_formed: bool
    schema_valid: bool
    only_xml: bool
    errors: list[str]
    tokens_input: int
    tokens_output: int
    duration_s: float
    model: str
    stop_reason: str | None

    @property
    def valid(self) -> bool:
        return self.well_formed and self.schema_valid


@dataclass
class ConversionResult:
    target: Target
    xml: str = ""  # XML der letzten Runde
    rounds: list[Round] = field(default_factory=list)
    # Abbruch durch einen Fehler beim LLM-Aufruf (z. B. Ablehnung, Netzwerk); wird mitgemessen.
    llm_error: str | None = None

    @property
    def syntactic_valid_first(self) -> bool:
        return bool(self.rounds) and self.rounds[0].valid

    @property
    def syntactic_valid_final(self) -> bool:
        return bool(self.rounds) and self.rounds[-1].valid

    @property
    def refinement_iterations(self) -> int:
        return max(len(self.rounds) - 1, 0)

    @property
    def tokens_input(self) -> int:
        return sum(r.tokens_input for r in self.rounds)

    @property
    def tokens_output(self) -> int:
        return sum(r.tokens_output for r in self.rounds)

    @property
    def duration_s(self) -> float:
        return sum(r.duration_s for r in self.rounds)

    def summary(self) -> dict:
        """Messwerte und Protokoll aller Runden als JSON-taugliches Dict."""
        return {
            "target": self.target,
            "syntactic_valid_first": self.syntactic_valid_first,
            "syntactic_valid_final": self.syntactic_valid_final,
            "refinement_iterations": self.refinement_iterations,
            "tokens_input": self.tokens_input,
            "tokens_output": self.tokens_output,
            "duration_s": round(self.duration_s, 2),
            "llm_error": self.llm_error,
            "rounds": [asdict(r) for r in self.rounds],
        }


def convert_with_refinement(
    client: LLMClient,
    target: Target,
    net: Net,
    max_iterations: int = 3,
    include_extras: bool = False,
    max_errors: int = 20,
) -> ConversionResult:
    conversation = Conversation(client, target, net, include_extras)
    result = ConversionResult(target)
    try:
        attempt = conversation.generate()
        while True:
            check = validate(attempt.xml, target, max_errors)
            errors = list(check.errors)
            if not check.valid and attempt.response.stop_reason in TRUNCATED:
                # Sonst sähe das LLM nur "Dokument endet unerwartet" ohne den Grund.
                errors.insert(0, "Your response was cut off at the output token limit. "
                                 "Produce a more compact document.")
            r = attempt.response
            result.xml = attempt.xml
            result.rounds.append(Round(
                index=len(result.rounds),
                well_formed=check.well_formed,
                schema_valid=check.schema_valid,
                only_xml=attempt.only_xml,
                errors=errors,
                tokens_input=r.tokens_input,
                tokens_output=r.tokens_output,
                duration_s=r.duration_s,
                model=r.model,
                stop_reason=r.stop_reason,
            ))
            if check.valid or result.refinement_iterations >= max_iterations:
                return result
            attempt = conversation.refine(errors)
    except LLMError as e:
        # Kein Absturz: Ein gescheiterter Aufruf ist ein Messergebnis (CLAUDE.md, Abschnitt 4).
        result.llm_error = f"{type(e).__name__}: {e}"
        return result


def run(input_path: Path, target: Target, config: Config) -> ConversionResult:
    net = load_ir(input_path, config.preprocess.subprocess_mode)
    return convert_with_refinement(
        create_client(config.llm),
        target,
        net,
        max_iterations=config.validation.max_refinement_iterations,
        include_extras=config.preprocess.include_extras_in_prompt,
        max_errors=config.validation.max_errors_reported,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Ein Netz nach BPMN oder YAWL konvertieren")
    parser.add_argument("--input", required=True, type=Path, help=".json (WoPeD-Next) oder .pnml")
    parser.add_argument("--target", required=True, choices=["bpmn", "yawl"])
    parser.add_argument("--config", default=None, help="andere Konfigurationsdatei")
    args = parser.parse_args()

    config = load_config(args.config) if args.config else load_config()
    print(f"{args.input.name} -> {args.target} | {config.llm.provider}:{config.llm.model}")
    result = run(args.input, args.target, config)

    for r in result.rounds:
        print(f"Runde {r.index}: valide={r.valid} (wohlgeformt={r.well_formed}) nur_XML={r.only_xml} | "
              f"Tokens {r.tokens_input}/{r.tokens_output} | {r.duration_s:.1f}s | {r.model}")
        for error in r.errors:
            print("   ", error)
    if result.llm_error:
        print("Abbruch:", result.llm_error)

    out_dir = config.paths.output
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{args.input.stem}.{args.target}"
    if result.xml:
        (out_dir / stem).write_text(result.xml, encoding="utf-8")
    (out_dir / f"{stem}.log.json").write_text(
        json.dumps(result.summary(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"Ausgabe: {out_dir / stem} (+ .log.json)")


if __name__ == "__main__":
    main()
