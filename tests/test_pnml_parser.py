"""Tests für den PNML-Parser.

Die kleinen Netze hier bilden das Exportformat von WoPeD nach (PNMLExport.java): Operatoren
erscheinen als innere Transitionen `<id>_op_<n>`, kombinierte Operatoren mit Center Place.
"""

from pathlib import Path

import pytest

from src.preprocess import load_ir
from src.preprocess.common import build_ir
from src.preprocess.pnml_parser import OPERATOR_TYPES, parse_pnml

ROOT = Path(__file__).resolve().parent.parent
GRAPHICS = '<graphics><position x="1" y="2"/><dimension x="40" y="40"/></graphics>'


def place(pid, name=None, tokens=0, operator=None):
    marking = f"<initialMarking><text>{tokens}</text></initialMarking>" if tokens else ""
    ts = (
        f'<toolspecific tool="WoPeD" version="1.0"><operator id="{operator[0]}" type="{operator[1]}"/></toolspecific>'
        if operator else ""
    )
    return (
        f'<place id="{pid}"><name><text>{name or pid}</text><graphics><offset x="0" y="0"/></graphics></name>'
        f"{GRAPHICS}{marking}{ts}</place>"
    )


def transition(tid, name=None, operator=None, extra=""):
    op = f'<operator id="{operator[0]}" type="{operator[1]}"/>' if operator else ""
    return (
        f'<transition id="{tid}"><name><text>{name or tid}</text></name>{GRAPHICS}'
        f'<toolspecific tool="WoPeD" version="1.0">{op}{extra}<time>0</time><timeUnit>1</timeUnit>'
        f"<orientation>1</orientation></toolspecific></transition>"
    )


def arc(src, tgt, weight=1):
    return (
        f'<arc id="a_{src}_{tgt}" source="{src}" target="{tgt}">'
        f"<inscription><text>{weight}</text></inscription></arc>"
    )


def pnml(*elements, namespace=""):
    xmlns = f' xmlns="{namespace}"' if namespace else ""
    return f'<?xml version="1.0"?><pnml{xmlns}><net id="n1" type="x"><name><text>Netz</text></name>{"".join(elements)}</net></pnml>'


def write(tmp_path, content, name="net.pnml"):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def xor_split_export():
    """i -> "Prüfen" (XOR-Split, 2 innere Transitionen) -> a | b -> o"""
    return pnml(
        place("i", "Eingang", tokens=1), place("a"), place("b"), place("o"),
        transition("t1_op_1", "Prüfen", operator=("t1", 104)),
        transition("t1_op_2", "Prüfen", operator=("t1", 104)),
        transition("ta", "A"), transition("tb", "B"),
        arc("i", "t1_op_1"), arc("t1_op_1", "a"),
        arc("i", "t1_op_2"), arc("t1_op_2", "b"),
        arc("a", "ta"), arc("b", "tb"), arc("ta", "o"), arc("tb", "o"),
    )


def test_inner_transitions_become_one_operator(tmp_path):
    raw = parse_pnml(write(tmp_path, xor_split_export()))
    assert set(raw.transitions) == {"t1", "ta", "tb"}
    assert raw.transitions["t1"].label == "Prüfen"
    assert (raw.transitions["t1"].split, raw.transitions["t1"].join) == ("XOR", None)
    # doppelte äußere Kante i -> t1 erscheint nur einmal
    assert raw.arcs[:3] == [("i", "t1", 1), ("t1", "a", 1), ("t1", "b", 1)]
    assert raw.marking == {"i": 1}
    assert raw.places["a"] is None and raw.places["i"] == "Eingang"


def test_combined_operator_with_center_place(tmp_path):
    """XOR-Join + XOR-Split (106): innere Join-Transitionen -> Center Place -> innere Split-Transitionen."""
    content = pnml(
        place("i", tokens=1), place("x"), place("y"), place("u"), place("v"), place("o"),
        place("P_CENTER_t2", operator=("t2", 106)),
        transition("t0", "Start", operator=("t0", 101)),
        transition("t2_op_1", "Weiterleiten", operator=("t2", 106)),
        transition("t2_op_2", "Weiterleiten", operator=("t2", 106)),
        transition("t2_op_3", "Weiterleiten", operator=("t2", 106)),
        transition("t2_op_4", "Weiterleiten", operator=("t2", 106)),
        transition("tu", "U"), transition("tv", "V"),
        transition("tj", "Ende", operator=("tj", 105)),
        arc("i", "t0"), arc("t0", "x"), arc("t0", "y"),
        arc("x", "t2_op_1"), arc("y", "t2_op_2"),
        arc("t2_op_1", "P_CENTER_t2"), arc("t2_op_2", "P_CENTER_t2"),
        arc("P_CENTER_t2", "t2_op_3"), arc("P_CENTER_t2", "t2_op_4"),
        arc("t2_op_3", "u"), arc("t2_op_4", "v"),
        arc("u", "tu"), arc("v", "tv"),
    )
    raw = parse_pnml(write(tmp_path, content))
    assert "P_CENTER_t2" not in raw.places
    assert (raw.transitions["t2"].split, raw.transitions["t2"].join) == ("XOR", "XOR")
    assert [a for a in raw.arcs if "t2" in a[:2]] == [
        ("x", "t2", 1), ("y", "t2", 1), ("t2", "u", 1), ("t2", "v", 1),
    ]


@pytest.mark.parametrize("code, expected", OPERATOR_TYPES.items())
def test_all_operator_codes(tmp_path, code, expected):
    content = pnml(
        place("i", tokens=1), place("o"),
        transition("t_op_1", "Op", operator=("t", code)), arc("i", "t_op_1"), arc("t_op_1", "o"),
    )
    t = build_ir(parse_pnml(write(tmp_path, content))).transitions["t1"]
    assert (t.split, t.join) == expected


def test_or_split_is_rejected(tmp_path):
    content = pnml(place("i", tokens=1), place("o"), transition("t", operator=("t", 103)),
                   arc("i", "t"), arc("t", "o"))
    with pytest.raises(ValueError, match="OR-Split"):
        parse_pnml(write(tmp_path, content))


def test_namespace_and_layout(tmp_path):
    path = write(tmp_path, xor_split_export().replace("<pnml>", '<pnml xmlns="pnml.woped.org">'))
    net = build_ir(parse_pnml(path))
    assert len(net.transitions) == 3
    serialized = net.to_llm_json()
    for word in ("position", "dimension", "offset", "orientation", "graphics"):
        assert word not in serialized


def test_arc_weight(tmp_path):
    content = pnml(place("i", tokens=1), place("o"), transition("t", "T"), arc("i", "t"), arc("t", "o", 2))
    assert build_ir(parse_pnml(write(tmp_path, content))).arcs == [("p1", "t1"), ("t1", "p2", 2)]


def test_extras(tmp_path):
    extra = (
        '<trigger id="" type="202"><graphics><position x="0" y="0"/></graphics></trigger>'
        '<transitionResource roleName="Sachbearbeiter" organizationalUnitName="Vertrieb"/>'
    )
    content = pnml(
        place("i", tokens=1), place("o"),
        transition("t", "Prüfen", extra=extra).replace("<time>0</time>", "<time>5</time>"),
        arc("i", "t"), arc("t", "o"),
    )
    extras = parse_pnml(write(tmp_path, content)).transitions["t"].extras
    assert extras.triggers == [{"type": "time"}]
    assert extras.resources == [{"role": "Sachbearbeiter", "orgUnit": "Vertrieb"}]
    assert extras.time == {"value": 5.0, "unit": "1"}


def subprocess_export():
    sub = (
        '<page id="sp"><net id="sp_net">'
        + place("m", "Vor Unterprozess") + place("s1") + place("n")
        + transition("x", "X") + transition("y", "Y")
        + arc("m", "x") + arc("x", "s1") + arc("s1", "y") + arc("y", "n")
        + "</net></page>"
    )
    return pnml(
        place("i", tokens=1), place("m", "Vor Unterprozess"), place("n"), place("o"),
        transition("a", "A"), transition("sp", "Rechnung archivieren", extra="<subprocess>true</subprocess>"),
        transition("c", "C"),
        arc("i", "a"), arc("a", "m"), arc("m", "sp"), arc("sp", "n"), arc("n", "c"), arc("c", "o"),
        sub,
    )


def test_subprocess_flat(tmp_path):
    net = load_ir(write(tmp_path, subprocess_export()))
    assert [t.label for t in net.transitions.values()] == ["A", "X", "Y", "C"]
    assert net.id_map["t2"] == "sp/x"


def test_subprocess_hierarchical(tmp_path):
    net = load_ir(write(tmp_path, subprocess_export()), "hierarchical")
    sp = next(t for t in net.transitions.values() if t.subprocess)
    assert sp.label == "Rechnung archivieren"
    assert [t.label for t in net.subnets[sp.subprocess].transitions.values()] == ["X", "Y"]


def test_subprocess_without_page(tmp_path):
    content = pnml(place("i", tokens=1), place("o"),
                   transition("sp", "S", extra="<subprocess>true</subprocess>"), arc("i", "sp"), arc("sp", "o"))
    with pytest.raises(ValueError, match="page"):
        parse_pnml(write(tmp_path, content))


def test_net_wrapped_in_single_page(tmp_path):
    inner = xor_split_export().split('<name><text>Netz</text></name>', 1)[1].rsplit("</net>", 1)[0]
    content = pnml(f'<page id="pg1">{inner}</page>')
    assert len(parse_pnml(write(tmp_path, content)).transitions) == 3


def test_travel_booking_pnml_and_json_give_same_ir():
    """Beide Parser müssen für dasselbe Netz dieselbe IR liefern."""
    from_pnml = load_ir(ROOT / "lean-woped/pnml/TravelBooking.pnml").to_llm_dict()
    from_json = load_ir(ROOT / "benchmark-set/TravelBooking.json").to_llm_dict()
    for key in ("start", "end", "places", "transitions", "arcs"):
        assert from_pnml[key] == from_json[key], key


def test_email_voting_uses_or_split_code():
    """EmailVoting.pnml markiert den Unterprozess mit Typ 103, das ist in WoPeD aber ein OR-Split."""
    with pytest.raises(ValueError, match="103"):
        load_ir(ROOT / "lean-woped/pnml/EmailVoting.pnml")
