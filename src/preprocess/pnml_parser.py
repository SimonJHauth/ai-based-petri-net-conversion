"""Parser für WoPeD-PNML.

Die Kodierung ist am WoPeD-Quellcode verifiziert (github.com/woped/WoPeD, Stand Dezember 2026):
- `OperatorTransitionModel.java`: Typcodes der Operatoren (101–109, s. OPERATOR_TYPES).
- `PNMLExport.java`: Ein Operator wird nicht als eine Transition gespeichert, sondern als seine
  *inneren* Transitionen (IDs `<Operator-ID>_op_<n>`). Jede trägt
  `<toolspecific tool="WoPeD"><operator id="<Operator-ID>" type="..."/></toolspecific>`.
  Kombinierte Operatoren (z. B. XOR-Join + XOR-Split) haben zusätzlich eine innere Stelle
  `P_CENTER_<Operator-ID>` mit demselben `<operator>`-Eintrag.
- `PNMLImport.java`: Beim Einlesen fasst WoPeD alle Transitionen mit derselben Operator-ID wieder
  zu einem Operator zusammen. Dieser Parser macht es genauso.
- Unterprozess: Transition mit `<subprocess>true</subprocess>`; ihr Inhalt steht in
  `<page id="<Transitions-ID>"><net>...</net></page>`.
- Besteht das Netz nur aus genau einer `<page>`, liegt der eigentliche Inhalt darin.
- Trigger-Typen (`TriggerModel.java`): 200 Ressource, 201 Nachricht, 202 Zeit.

Entfernt werden alle Grafikangaben (position, dimension, offset, Schrift, Orientierung).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from src.ir import Operator, TransitionExtras
from src.preprocess.common import RawNet, RawTransition

# Typcode -> (split, join), siehe OperatorTransitionModel.java
OPERATOR_TYPES: dict[int, tuple[Operator | None, Operator | None]] = {
    101: ("AND", None),   # AND_SPLIT_TYPE
    102: (None, "AND"),   # AND_JOIN_TYPE
    104: ("XOR", None),   # XOR_SPLIT_TYPE
    105: (None, "XOR"),   # XOR_JOIN_TYPE
    106: ("XOR", "XOR"),  # XORJOIN_XORSPLIT_TYPE
    107: ("AND", "AND"),  # AND_SPLITJOIN_TYPE
    108: ("XOR", "AND"),  # ANDJOIN_XORSPLIT_TYPE
    109: ("AND", "XOR"),  # XORJOIN_ANDSPLIT_TYPE
}
# OR-Splits haben keine eindeutige Petrinetz-Semantik und sind in BPMN/YAWL hier nicht erlaubt.
UNSUPPORTED_OPERATOR_TYPES = {103: "OR-Split"}

TRIGGER_TYPES = {200: "resource", 201: "message", 202: "time"}


def parse_pnml(source: str | Path) -> RawNet:
    root = ET.parse(source).getroot()
    net = _child(root, "net")
    if net is None:
        raise ValueError("Kein PNML: Element <net> fehlt")
    return _parse_net(net)


# --- Hilfsfunktionen für XML (unabhängig davon, ob ein Namensraum gesetzt ist) ---


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in element if _local(c.tag) == name]


def _child(element: ET.Element, name: str) -> ET.Element | None:
    found = _children(element, name)
    return found[0] if found else None


def _text(element: ET.Element | None, *path: str) -> str | None:
    """Text des Unterelements `path` (z. B. "name", "text"), sonst None."""
    for name in path:
        if element is None:
            return None
        element = _child(element, name)
    return element.text if element is not None else None


def _woped_toolspecific(element: ET.Element) -> list[ET.Element]:
    return [t for t in _children(element, "toolspecific") if t.get("tool") == "WoPeD"]


def _operator(element: ET.Element) -> tuple[str, int] | None:
    for ts in _woped_toolspecific(element):
        op = _child(ts, "operator")
        if op is not None:
            return op.get("id"), int(op.get("type"))
    return None


# --- Netz einlesen ---


def _parse_net(net: ET.Element) -> RawNet:
    content = net
    pages = _children(net, "page")
    if not _children(net, "place") and not _children(net, "transition") and len(pages) == 1:
        content = pages[0]  # wie PNMLImport.importNet()

    # Innere Elemente von Operatoren auf die Operator-ID abbilden
    alias: dict[str, str] = {}
    # Center Places kombinierter Operatoren tragen ebenfalls einen <operator>-Eintrag
    internal_places = {p.get("id") for p in _children(content, "place") if _operator(p) is not None}

    places: dict[str, str | None] = {}
    marking: dict[str, int] = {}
    for place in _children(content, "place"):
        pid = place.get("id")
        if pid in internal_places:
            continue
        places[pid] = _name(place, pid)
        tokens = _text(place, "initialMarking", "text")
        if tokens and int(tokens.strip()) > 0:
            marking[pid] = int(tokens.strip())

    transitions: dict[str, RawTransition] = {}
    subnet_pages = {page.get("id"): page for page in _children(content, "page")}
    subnets: dict[str, RawNet] = {}
    for transition in _children(content, "transition"):
        tid = transition.get("id")
        op = _operator(transition)
        if op is not None:
            op_id, op_type = op
            alias[tid] = op_id
            if op_id in transitions:
                continue  # weitere innere Transition desselben Operators
            if op_type in UNSUPPORTED_OPERATOR_TYPES:
                raise ValueError(
                    f"Transition {tid}: Operatortyp {op_type} ({UNSUPPORTED_OPERATOR_TYPES[op_type]}) "
                    "wird nicht unterstützt"
                )
            if op_type not in OPERATOR_TYPES:
                raise ValueError(f"Transition {tid}: unbekannter Operatortyp {op_type}")
            split, join = OPERATOR_TYPES[op_type]
            transitions[op_id] = RawTransition(
                label=_name(transition, op_id), split=split, join=join, extras=_extras(transition)
            )
        elif _is_subprocess(transition):
            if tid not in subnet_pages:
                raise ValueError(f"Unterprozess {tid}: zugehörige <page> fehlt")
            sub_net = _child(subnet_pages[tid], "net")
            if sub_net is None:
                raise ValueError(f"Unterprozess {tid}: <page> enthält kein <net>")
            subnets[tid] = _parse_net(sub_net)
            transitions[tid] = RawTransition(
                label=_name(transition, tid), subnet_id=tid, extras=_extras(transition)
            )
        else:
            transitions[tid] = RawTransition(label=_name(transition, tid), extras=_extras(transition))

    arcs: list[tuple[str, str, int]] = []
    seen: set[tuple[str, str]] = set()
    for arc in _children(content, "arc"):
        src, tgt = arc.get("source"), arc.get("target")
        if src in internal_places or tgt in internal_places:
            continue  # Kante innerhalb eines Operators
        src, tgt = alias.get(src, src), alias.get(tgt, tgt)
        if (src, tgt) in seen:
            continue  # mehrere innere Transitionen erzeugen dieselbe äußere Kante
        seen.add((src, tgt))
        weight = _text(arc, "inscription", "text")
        arcs.append((src, tgt, int(weight.strip()) if weight and weight.strip() else 1))

    return RawNet(
        id=net.get("id") or "net",
        name=_text(net, "name", "text"),
        places=places,
        transitions=transitions,
        arcs=arcs,
        marking=marking,
        subnets=subnets,
    )


def _name(element: ET.Element, own_id: str) -> str | None:
    """Wie im JSON-Parser: Ein Name, der nur die ID wiederholt, gilt als unbenannt."""
    name = _text(element, "name", "text")
    if not name or not name.strip() or name == own_id:
        return None
    return name


def _is_subprocess(transition: ET.Element) -> bool:
    return any(
        (_text(ts, "subprocess") or "").strip().lower() == "true"
        for ts in _woped_toolspecific(transition)
    )


def _extras(transition: ET.Element) -> TransitionExtras:
    extras = TransitionExtras()
    for ts in _woped_toolspecific(transition):
        trigger = _child(ts, "trigger")
        if trigger is not None and trigger.get("type"):
            code = int(trigger.get("type"))
            extras.triggers.append({"type": TRIGGER_TYPES.get(code, str(code))})
        resource = _child(ts, "transitionResource")
        if resource is not None:
            entry: dict[str, Any] = {
                k: v
                for k, v in (
                    ("role", resource.get("roleName")),
                    ("orgUnit", resource.get("organizationalUnitName")),
                )
                if v
            }
            if entry:
                extras.resources.append(entry)
        time = _text(ts, "time")
        if time and float(time) > 0:
            extras.time = {"value": float(time), "unit": _text(ts, "timeUnit")}
    return extras
