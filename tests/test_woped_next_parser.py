from pathlib import Path

import pytest

from src.preprocess import load_ir
from src.preprocess.common import build_ir, clean_label
from src.preprocess.woped_next_parser import OPERATOR_TYPES, parse_woped_next
from tests.factories import POS, woped_next

ROOT = Path(__file__).resolve().parent.parent


def ir(data, mode="flat"):
    return build_ir(parse_woped_next(data), mode)


def test_sequence():
    net = ir(woped_next(
        places=[("i", "Eingang"), "m", ("o", "Ende")],
        transitions=[("a", "Antrag prüfen"), ("b", "Entscheiden")],
        arcs=[("i", "a"), ("a", "m"), ("m", "b"), ("b", "o")],
    ))
    assert net.start == "p1" and net.end == "p3"
    assert net.places == {"p1": "Eingang", "p2": None, "p3": "Ende"}
    assert net.transitions["t1"].label == "Antrag prüfen"
    assert net.arcs == [("p1", "t1"), ("t1", "p2"), ("p2", "t2"), ("t2", "p3")]
    assert net.marking == {"p1": 1}
    assert net.id_map == {"p1": "i", "t1": "a", "p2": "m", "t2": "b", "p3": "o"}


def xor_net():
    return woped_next(
        places=["i", "x", "y", "u", "v", "o"],
        transitions=[("a", "A"), ("b", "B")],
        operators={"s": ("Entscheiden", "xor-split"), "j": ("Zusammenführen", "xor-join")},
        arcs=[("i", "s"), ("s", "x"), ("s", "y"), ("x", "a"), ("y", "b"),
              ("a", "u"), ("b", "v"), ("u", "j"), ("v", "j"), ("j", "o")],
    )


def test_xor():
    net = ir(xor_net())
    by_label = {t.label: t for t in net.transitions.values()}
    assert by_label["Entscheiden"].split == "XOR" and by_label["Entscheiden"].join is None
    assert by_label["Zusammenführen"].join == "XOR" and by_label["Zusammenführen"].split is None
    assert by_label["A"].split is None and by_label["A"].join is None


def test_and():
    net = ir(woped_next(
        places=["i", "x", "y", "u", "v", "o"],
        transitions=[("a", "A"), ("b", "B")],
        operators={"s": ("Verteilen", "and-split"), "j": ("Synchronisieren", "and-join")},
        arcs=[("i", "s"), ("s", "x"), ("s", "y"), ("x", "a"), ("y", "b"),
              ("a", "u"), ("b", "v"), ("u", "j"), ("v", "j"), ("j", "o")],
    ))
    by_label = {t.label: t for t in net.transitions.values()}
    assert by_label["Verteilen"].split == "AND"
    assert by_label["Synchronisieren"].join == "AND"


def test_loop():
    # i -> A -> m -> Prüfen (XOR-Split) -> o  bzw. zurück über "Nacharbeiten" nach m
    net = ir(woped_next(
        places=["i", "m", "r", "o"],
        transitions=[("a", "A"), ("n", "Nacharbeiten")],
        operators={"c": ("Prüfen", "xor-split")},
        arcs=[("i", "a"), ("a", "m"), ("m", "c"), ("c", "o"), ("c", "r"), ("r", "n"), ("n", "m")],
    ))
    assert net.start == "p1"
    assert net.places[net.end] is None
    m = next(k for k, v in net.id_map.items() if v == "m")
    assert len(net.preset(m)) == 2  # Rücksprung bleibt erhalten


@pytest.mark.parametrize("op_type, expected", OPERATOR_TYPES.items())
def test_all_operator_types(op_type, expected):
    net = ir(woped_next(
        places=["i", "o"], transitions=[], operators={"op": ("Op", op_type)},
        arcs=[("i", "op"), ("op", "o")],
    ))
    t = net.transitions["t1"]
    assert (t.split, t.join) == expected


def test_unknown_operator_type():
    with pytest.raises(ValueError, match="Unbekannter Operatortyp"):
        parse_woped_next(woped_next(
            places=["i", "o"], transitions=[], operators={"op": ("Op", "or-split")},
            arcs=[("i", "op"), ("op", "o")],
        ))


def test_unnamed_elements_have_no_label():
    net = ir(woped_next(places=["p1", "p2"], transitions=["t1"], arcs=[("p1", "t1"), ("t1", "p2")]))
    assert net.places == {"p1": None, "p2": None}
    assert net.transitions["t1"].label is None


def test_label_cleanup():
    assert clean_label("  Antrag\nprüfen\t ") == "Antrag prüfen"
    assert clean_label("Kunde informieren​") == "Kunde informieren"
    assert clean_label("Größe & Preis (€)") == "Größe & Preis (€)"
    assert clean_label("  ") is None
    assert clean_label(None) is None


def test_layout_is_removed():
    data = xor_net()
    data["arcs"][0]["waypoints"] = [{"x": 1, "y": 2}]
    data["arcs"][0]["routingMode"] = "manual"
    serialized = ir(data).to_llm_json()
    for word in ("position", "waypoints", "routingMode", "metadata"):
        assert word not in serialized


def test_arc_weight_is_kept():
    data = woped_next(places=["i", "o"], transitions=["a"], arcs=[("i", "a"), ("a", "o")])
    data["arcs"][1]["weight"] = 2
    assert ir(data).arcs == [("p1", "t1"), ("t1", "p2", 2)]


def test_missing_token_defaults_to_start():
    data = woped_next(places=["i", "o"], transitions=["a"], arcs=[("i", "a"), ("a", "o")])
    data["places"][0]["tokens"] = 0
    assert ir(data).marking == {"p1": 1}


@pytest.mark.parametrize(
    "arcs, message",
    [
        ([("i", "a"), ("a", "o"), ("x", "a")], "kein Workflownetz"),  # zwei Startstellen
        ([("i", "a"), ("a", "o"), ("a", "x")], "kein Workflownetz"),  # zwei Endstellen
        ([("i", "a"), ("a", "zz")], "unbekannten Knoten"),
    ],
)
def test_no_workflow_net(arcs, message):
    data = woped_next(places=["i", "o", "x"], transitions=["a"], arcs=arcs)
    with pytest.raises(ValueError, match=message):
        ir(data)


def test_reference_example_is_rejected():
    """Das Referenzbeispiel deckt nur das Schema ab und enthält Kanten Stelle->Stelle."""
    with pytest.raises(ValueError):
        load_ir(ROOT / "lean-woped/reference-full-woped.json")


def subprocess_net():
    data = woped_next(
        places=[("i", "Eingang"), ("m", "Vor Unterprozess"), "n", ("o", "Ende")],
        transitions=[("a", "A"), ("c", "C")],
        arcs=[("i", "a"), ("a", "m"), ("m", "sp"), ("sp", "n"), ("n", "c"), ("c", "o")],
    )
    data["subProcesses"] = [
        {"id": "sp", "name": "Rechnung archivieren", "position": POS, "subNetId": "sub", "collapsed": True}
    ]
    data["subNets"] = {"sub": woped_next(
        places=[("s1", "Rechnung erstellt"), "s2", "s3"],
        transitions=[("x", "X"), ("y", "Y")],
        arcs=[("s1", "x"), ("x", "s2"), ("s2", "y"), ("y", "s3")],
    ) | {"id": "sub"}}
    data["subNets"]["sub"]["places"][0]["tokens"] = 0
    return data


def test_subprocess_flat():
    net = ir(subprocess_net())
    labels = [t.label for t in net.transitions.values()]
    assert labels == ["A", "X", "Y", "C"]
    assert not net.subnets
    # Eingangsstelle des Unterprozesses behält die Beschriftung des Elternnetzes
    assert net.places["p2"] == "Vor Unterprozess"
    assert net.id_map["t2"] == "sp/x"
    assert net.arcs == [
        ("p1", "t1"), ("t1", "p2"), ("p2", "t2"), ("t2", "p3"),
        ("p3", "t3"), ("t3", "p4"), ("p4", "t4"), ("t4", "p5"),
    ]


def test_subprocess_hierarchical():
    net = ir(subprocess_net(), mode="hierarchical")
    sp = next(t for t in net.transitions.values() if t.subprocess)
    assert sp.label == "Rechnung archivieren" and sp.subprocess == "s1"
    assert net.id_map["s1"] == "sub"
    sub = net.subnets["s1"]
    assert [t.label for t in sub.transitions.values()] == ["X", "Y"]
    assert "subnets" in net.to_llm_dict()


def test_subprocess_needs_single_input_and_output():
    data = subprocess_net()
    data["arcs"].append({"id": "extra", "sourceId": "a", "targetId": "sp", "weight": 1, "waypoints": []})
    with pytest.raises(ValueError):
        ir(data)


def test_missing_subnet():
    data = subprocess_net()
    del data["subNets"]
    with pytest.raises(ValueError, match="fehlt"):
        ir(data)


def test_extras_from_reference_are_collected():
    """Beschreibung, Trigger, Zeiten und Kapazitäten aus dem Referenzbeispiel landen in den Extras."""
    raw = parse_woped_next(ROOT / "lean-woped/reference-full-woped.json")
    validate = raw.transitions["t-validate"].extras
    assert validate.description == "Check customer and order"
    assert {"type": "time", "delay": 2, "timeUnit": "hours"} in validate.triggers
    assert raw.transitions["t-pack"].extras.time == {"type": "constant", "params": [8]}
    assert raw.capacities == {"p-validated": 10}


def test_resources_are_collected():
    """WoPeD-Next unterstützt Ressourcen derzeit nicht; der Parser liest sie trotzdem, falls vorhanden."""
    data = woped_next(places=["i", "o"], transitions=[("t", "Packen")], arcs=[("i", "t"), ("t", "o")])
    data["resources"] = [{"id": "r1", "name": "Lager", "type": "machine", "capacity": 2, "roleId": "ro1"}]
    data["roles"] = [{"id": "ro1", "name": "Versand"}]
    data["allocations"] = [{"id": "al1", "resourceId": "r1", "transitionId": "t", "units": 1}]
    data["simulation"] = {"resourceModel": {
        "resources": [], "transitionResources": {"t": [{"resourceId": "r1", "units": 1}]},
    }}
    extras = parse_woped_next(data).transitions["t"].extras
    # Doppelte Angabe (Allokation + Ressourcenmodell) erscheint nur einmal
    assert extras.resources == [{"resource": "r1", "units": 1, "name": "Lager", "role": "Versand"}]


def test_loan_application_benchmark():
    net = load_ir(ROOT / "benchmark-set/LoanApplication.json")
    assert net.name == "Loan Application"
    assert net.places[net.start] == "start" and net.places[net.end] == "end"
    assert len(net.places) == 16 and len(net.transitions) == 12 and len(net.arcs) == 31
    ops = {t.label: (t.split, t.join) for t in net.transitions.values() if t.split or t.join}
    assert ops == {
        "clone": ("AND", None),
        "check form": ("XOR", None),
        "merge": (None, "AND"),
        "decide": ("XOR", None),
        "archive": (None, "XOR"),
    }
    # Jede Original-ID kommt genau einmal in der Mapping-Tabelle vor
    assert sorted(net.id_map.values()) == sorted(
        [f"p{i}" for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 13, 15, 16, 17, 18, 19)]
        + [f"t{i}" for i in (1, 3, 4, 5, 7, 8, 10, 12, 13, 14, 15, 17)]
    )
