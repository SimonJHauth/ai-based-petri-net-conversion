"""Stufe 3a: Wohlgeformtheit und XSD-Prüfung der LLM-Ausgabe.

Geprüft wird gegen die offiziellen Schemas in `schemas/`:
- BPMN 2.0: OMG-Schemas `BPMN20.xsd` (bindet Semantic.xsd, BPMNDI.xsd, DI.xsd, DC.xsd ein)
- YAWL 4.0: `YAWL_Schema4.0.xsd` der YAWL Foundation

Die Fehlermeldungen gehen beim Self-Refinement an das LLM zurück. Sie werden deshalb kompakt
gehalten: mit Zeilennummer, ohne Dateipfad, doppelte Meldungen nur einmal, höchstens
`max_errors` Stück.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from lxml import etree

from src.config import ROOT
from src.convert.converter import Target

SCHEMA_DIR = ROOT / "schemas"
SCHEMA_FILES: dict[Target, Path] = {
    "bpmn": SCHEMA_DIR / "bpmn" / "BPMN20.xsd",
    "yawl": SCHEMA_DIR / "yawl" / "YAWL_Schema4.0.xsd",
}


@dataclass
class ValidationResult:
    well_formed: bool
    schema_valid: bool
    errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.well_formed and self.schema_valid


@cache
def load_schema(target: Target) -> etree.XMLSchema:
    """Lädt das XSD einmal pro Zielsprache. Eingebundene Dateien werden relativ dazu gefunden."""
    path = SCHEMA_FILES[target]
    if not path.exists():
        raise FileNotFoundError(f"Schema fehlt: {path} (offizielle Datei in schemas/ ablegen)")
    return etree.XMLSchema(etree.parse(str(path)))


def validate(xml: str, target: Target, max_errors: int = 20) -> ValidationResult:
    # Die LLM-Ausgabe ist nicht vertrauenswürdig: keine Entitäten auflösen, nichts nachladen.
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        # Als Bytes übergeben, sonst lehnt lxml Dokumente mit encoding-Deklaration ab.
        document = etree.fromstring(xml.encode("utf-8"), parser)
    except etree.XMLSyntaxError as error:
        messages = [_format(e.line, e.message) for e in error.error_log] or [str(error)]
        return ValidationResult(False, False, compact_errors(messages, max_errors))

    schema = load_schema(target)
    schema.validate(document)
    messages = [_format(e.line, e.message) for e in schema.error_log]
    messages += _unresolved_idrefs(document, target)
    if not messages:
        return ValidationResult(True, True)
    return ValidationResult(True, False, compact_errors(messages, max_errors))


# --- ID/IDREF ---
# Laut XSD-Standard ist ein Dokument nur gültig, wenn jede IDREF auf eine vorhandene ID zeigt.
# libxml2 (und damit lxml) prüft das bei der XSD-Validierung nicht (im Test nachgewiesen). Die
# Prüfung wird deshalb hier ergänzt. Betroffen ist BPMN (z. B. sourceRef/targetRef von
# sequenceFlow); YAWL verwendet stattdessen xs:key/xs:keyref, die libxml2 prüft.

XSD_NS = "http://www.w3.org/2001/XMLSchema"


@cache
def _idref_names(target: Target) -> tuple[frozenset[str], frozenset[str]]:
    """Namen der Attribute und Elemente vom Typ xsd:IDREF, gelesen aus den Schemadateien."""
    attributes: set[str] = set()
    elements: set[str] = set()
    for path in SCHEMA_FILES[target].parent.glob("*.xsd"):
        root = etree.parse(str(path)).getroot()
        for kind, names in (("attribute", attributes), ("element", elements)):
            for decl in root.iter(f"{{{XSD_NS}}}{kind}"):
                if (decl.get("type") or "").split(":")[-1] == "IDREF" and decl.get("name"):
                    names.add(decl.get("name"))
    return frozenset(attributes), frozenset(elements)


def _unresolved_idrefs(document: etree._Element, target: Target) -> list[str]:
    attributes, elements = _idref_names(target)
    if not attributes and not elements:
        return []
    ids = {e.get("id") for e in document.iter() if e.get("id")}
    errors = []
    for element in document.iter(etree.Element):
        name = etree.QName(element).localname
        refs = [(f"attribute '{a}'", element.get(a)) for a in attributes if element.get(a)]
        if name in elements and element.text:
            refs.append(("value", element.text.strip()))
        for what, ref in refs:
            # Bei manchen Elementen (z. B. association) ist sourceRef ein QName mit Präfix.
            if ref.split(":")[-1] not in ids:
                errors.append(_format(
                    element.sourceline,
                    f"Element '{name}', {what}: '{ref}' does not refer to an existing id.",
                ))
    return errors


def _format(line: int, message: str) -> str:
    # "{http://www.omg.org/spec/BPMN/20100524/MODEL}task" -> "task": spart Tokens, Sinn bleibt.
    message = re.sub(r"\{[^}]*\}", "", message)
    return f"Line {line}: {message}" if line else message


def compact_errors(messages: list[str], max_errors: int) -> list[str]:
    unique = list(dict.fromkeys(messages))
    if len(unique) > max_errors:
        rest = len(unique) - max_errors
        unique = unique[:max_errors] + [f"... and {rest} more errors"]
    return unique
