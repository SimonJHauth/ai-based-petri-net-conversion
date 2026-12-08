"""Stufe 1: regelbasierte Verschlankung. Einstieg: `load_ir`."""

from __future__ import annotations

from pathlib import Path

from src.ir import Net
from src.preprocess.common import SubprocessMode, build_ir
from src.preprocess.woped_next_parser import parse_woped_next


def load_ir(path: str | Path, subprocess_mode: SubprocessMode = "flat") -> Net:
    """Liest eine Eingabedatei und gibt die IR zurück. Das Format wird an der Endung erkannt."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".json":
        raw = parse_woped_next(path)
    elif suffix == ".pnml":
        raise NotImplementedError("PNML-Parser folgt, sobald Beispieldateien vorliegen")
    else:
        raise ValueError(f"Unbekanntes Eingabeformat: {path.name}")
    return build_ir(raw, subprocess_mode)
