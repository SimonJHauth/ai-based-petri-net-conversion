"""Parser für WoPeD-Next-JSON (Format siehe lean-woped/woped-next.schema.json).

Analysiert an `benchmark-set/Loan Application.json` und `lean-woped/reference-full-woped.json`:
- Operatoren stehen als *einzelne* Elemente in `operators[]` mit `operatorType`
  (z. B. "xor-split", "and-join-xor-split").
- Unbenannte Stellen tragen ihre eigene ID als Namen ("name": "p2").
- Unterprozesse stehen in `subProcesses[]` und verweisen über `subNetId` auf `subNets`
  (auf oberster Ebene der Datei).
- Entfernt werden: position, waypoints, routingMode, metadata, Simulationskonfiguration.

`name` ist die sichtbare Aufgabenbezeichnung (mit dem Team abgestimmt). Das optionale Feld
`label` ist eine zusätzliche Beschreibung und wird als `description` unter den Extras mitgeführt,
nicht als Task-Name.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.ir import Operator, TransitionExtras
from src.preprocess.common import RawNet, RawTransition

# operatorType -> (split, join)
OPERATOR_TYPES: dict[str, tuple[Operator | None, Operator | None]] = {
    "and-split": ("AND", None),
    "and-join": (None, "AND"),
    "xor-split": ("XOR", None),
    "xor-join": (None, "XOR"),
    "and-split-join": ("AND", "AND"),
    "xor-split-join": ("XOR", "XOR"),
    "and-join-xor-split": ("XOR", "AND"),
    "xor-join-and-split": ("AND", "XOR"),
}


def parse_woped_next(source: str | Path | dict[str, Any]) -> RawNet:
    """Liest eine WoPeD-Next-JSON-Datei (oder ein bereits geladenes dict)."""
    if isinstance(source, dict):
        data = source
    else:
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    for key in ("id", "places", "transitions", "arcs"):
        if key not in data:
            raise ValueError(f"Kein WoPeD-Next-JSON: Feld {key!r} fehlt")
    return _parse_net(data, data.get("subNets", {}), _root_extras(data), set())


def _name(element: dict[str, Any]) -> str | None:
    """Name eines Elements; ein Name, der nur die ID wiederholt, gilt als unbenannt."""
    name = element.get("name")
    if not name or not name.strip() or name == element["id"]:
        return None
    return name


def _parse_net(
    data: dict[str, Any],
    all_subnets: dict[str, dict[str, Any]],
    extras: dict[str, TransitionExtras],
    resolving: set[str],
) -> RawNet:
    places: dict[str, str | None] = {}
    marking: dict[str, int] = {}
    capacities: dict[str, int] = {}
    for p in data["places"]:
        places[p["id"]] = _name(p)
        if p.get("tokens", 0) > 0:
            marking[p["id"]] = p["tokens"]
        # -1 bzw. 0 bedeutet in WoPeD-Next "unbegrenzt"
        if p.get("capacity", -1) > 0:
            capacities[p["id"]] = p["capacity"]

    transitions: dict[str, RawTransition] = {}

    def add(element: dict[str, Any], **kwargs: Any) -> None:
        if element["id"] in transitions or element["id"] in places:
            raise ValueError(f"ID {element['id']!r} ist mehrfach vergeben")
        e = extras.get(element["id"], TransitionExtras()).model_copy(deep=True)
        if element.get("label", "").strip():
            e.description = element["label"]
        e.triggers = [{k: v for k, v in tr.items() if k != "id"} for tr in element.get("triggers", [])]
        transitions[element["id"]] = RawTransition(label=_name(element), extras=e, **kwargs)

    for t in data["transitions"]:
        add(t)
    for op in data.get("operators", []):
        op_type = op.get("operatorType")
        if op_type not in OPERATOR_TYPES:
            raise ValueError(f"Unbekannter Operatortyp {op_type!r} bei {op['id']}")
        split, join = OPERATOR_TYPES[op_type]
        add(op, split=split, join=join)
    for sp in data.get("subProcesses", []):
        add(sp, subnet_id=sp["subNetId"])

    subnets: dict[str, RawNet] = {}
    for sp in data.get("subProcesses", []):
        sub_id = sp["subNetId"]
        if sub_id in resolving:
            raise ValueError(f"Unterprozess {sp['id']} bindet sich rekursiv selbst ein")
        if sub_id in all_subnets and sub_id not in subnets:
            sub_data = all_subnets[sub_id]
            subnets[sub_id] = _parse_net(sub_data, all_subnets, _root_extras(sub_data), resolving | {sub_id})

    arcs = [(a["sourceId"], a["targetId"], a.get("weight", 1)) for a in data["arcs"]]
    return RawNet(
        id=data["id"],
        name=data.get("name"),
        places=places,
        transitions=transitions,
        arcs=arcs,
        marking=marking,
        capacities=capacities,
        subnets=subnets,
    )


def _root_extras(data: dict[str, Any]) -> dict[str, TransitionExtras]:
    """Sammelt Ressourcen und Zeiten je Transition aus den optionalen Erweiterungen."""
    resource_names = {r["id"]: r for r in data.get("resources", [])}
    role_names = {r["id"]: r.get("name", r["id"]) for r in data.get("roles", [])}
    simulation = data.get("simulation") or {}
    resource_model = simulation.get("resourceModel") or data.get("resourceModel") or {}
    time_model = simulation.get("timeModel") or data.get("timeModel") or {}

    extras: dict[str, TransitionExtras] = {}

    def add_resource(transition_id: str, resource_id: str, units: Any) -> None:
        entry: dict[str, Any] = {"resource": resource_id, "units": units}
        definition = resource_names.get(resource_id, {})
        if definition.get("name"):
            entry["name"] = definition["name"]
        if definition.get("roleId"):
            entry["role"] = role_names.get(definition["roleId"], definition["roleId"])
        e = extras.setdefault(transition_id, TransitionExtras())
        if entry not in e.resources:
            e.resources.append(entry)

    for tid, requirements in resource_model.get("transitionResources", {}).items():
        for req in requirements:
            add_resource(tid, req["resourceId"], req["units"])
    for alloc in data.get("allocations", []):
        add_resource(alloc["transitionId"], alloc["resourceId"], alloc["units"])
    for tid, distribution in time_model.get("transitionTimes", {}).items():
        extras.setdefault(tid, TransitionExtras()).time = distribution
    return extras
