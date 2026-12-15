"""Lädt und prüft config.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.yaml"


class PathsConfig(BaseModel):
    benchmark_json: Path = Path("benchmark-set")
    benchmark_pnml: Path = Path("data/input/pnml")
    output: Path = Path("data/output")
    results: Path = Path("results")


class PreprocessConfig(BaseModel):
    subprocess_mode: Literal["flat", "hierarchical"] = "flat"
    include_extras_in_prompt: bool = False


class LLMConfig(BaseModel):
    provider: str = "anthropic"
    model: str = "claude-opus-5-5"
    max_tokens: int = 64000
    temperature: float | None = None
    # Gültige Werte hängen vom Anbieter ab ("none"/"minimal" gibt es z. B. nur bei OpenAI).
    effort: Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"] | None = "high"
    refusal_fallback: bool = True  # nur Anthropic
    timeout_s: float = 600
    base_url: str | None = None  # nur OpenAI-kompatible Anbieter; null = api.openai.com


class ValidationConfig(BaseModel):
    max_errors_reported: int = 20
    max_refinement_iterations: int = 3


class RenderConfig(BaseModel):
    bpmn_layout: bool = True


class Config(BaseModel):
    paths: PathsConfig = PathsConfig()
    preprocess: PreprocessConfig = PreprocessConfig()
    llm: LLMConfig = LLMConfig()
    validation: ValidationConfig = ValidationConfig()
    render: RenderConfig = RenderConfig()


def load_config(path: str | Path = DEFAULT_CONFIG) -> Config:
    # API-Schlüssel aus .env in die Umgebungsvariablen übernehmen (bereits gesetzte bleiben).
    load_dotenv(ROOT / ".env")
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    config = Config.model_validate(data)
    # Relative Pfade beziehen sich auf das Projektverzeichnis, nicht auf das Arbeitsverzeichnis.
    for name in PathsConfig.model_fields:
        value = getattr(config.paths, name)
        if not value.is_absolute():
            setattr(config.paths, name, ROOT / value)
    return config
