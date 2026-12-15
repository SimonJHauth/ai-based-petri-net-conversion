"""Erzeugt kleine WoPeD-Next-JSON-Netze für Tests, ohne Layoutdaten von Hand zu schreiben."""

from typing import Any

POS = {"x": 0, "y": 0}


def woped_next(
    places: list[str | tuple[str, str]],
    transitions: list[str | tuple[str, str]],
    arcs: list[tuple[str, str]],
    operators: dict[str, tuple[str, str]] | None = None,
    start: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """places/transitions: ID oder (ID, Name); operators: {ID: (Name, operatorType)}.

    Die Marke liegt auf `start` (Standard: erste Stelle).
    """
    places = [p if isinstance(p, tuple) else (p, p) for p in places]
    transitions = [t if isinstance(t, tuple) else (t, t) for t in transitions]
    start = start or places[0][0]
    return {
        "id": "test-net",
        "name": "Test",
        "places": [
            {"id": pid, "name": name, "position": POS, "tokens": int(pid == start), "capacity": -1}
            for pid, name in places
        ],
        "transitions": [{"id": tid, "name": name, "position": POS} for tid, name in transitions],
        "operators": [
            {"id": oid, "name": name, "position": POS, "operatorType": op_type}
            for oid, (name, op_type) in (operators or {}).items()
        ],
        "subProcesses": [],
        "arcs": [
            {"id": f"a{i}", "sourceId": s, "targetId": t, "weight": 1, "waypoints": []}
            for i, (s, t) in enumerate(arcs)
        ],
        **extra,
    }


def xor_choice_net():
    """IR passend zu den Beispieldokumenten BPMN/YAWL in test_schema.py:
    Prüfen (XOR-Split) -> Annehmen | Ablehnen -> Ende."""
    from src.preprocess.common import build_ir
    from src.preprocess.woped_next_parser import parse_woped_next

    return build_ir(parse_woped_next(woped_next(
        places=["i", "a", "b", "o"],
        transitions=[("t2", "Annehmen"), ("t3", "Ablehnen")],
        operators={"t1": ("Prüfen", "xor-split")},
        arcs=[("i", "t1"), ("t1", "a"), ("t1", "b"), ("a", "t2"), ("b", "t3"), ("t2", "o"), ("t3", "o")],
    )))
