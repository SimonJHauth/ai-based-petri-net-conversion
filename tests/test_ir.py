import pytest
from pydantic import ValidationError

from src.ir import Net, Transition


def sequence_net(**overrides) -> Net:
    data = dict(
        id="seq",
        start="p1",
        end="p2",
        places={"p1": "start", "p2": None},
        transitions={"t1": Transition(label="A")},
        arcs=[("p1", "t1"), ("t1", "p2")],
        marking={"p1": 1},
    )
    data.update(overrides)
    return Net(**data)


def test_valid_net_and_helpers():
    net = sequence_net()
    assert net.preset("t1") == ["p1"]
    assert net.postset("t1") == ["p2"]
    assert net.weight(("p1", "t1")) == 1
    assert net.weight(("p1", "t1", 3)) == 3


def test_llm_dict_is_compact():
    data = sequence_net().to_llm_dict()
    assert data == {
        "id": "seq",
        "start": "p1",
        "end": "p2",
        "places": {"p1": "start", "p2": None},
        "transitions": {"t1": {"label": "A"}},
        "arcs": [["p1", "t1"], ["t1", "p2"]],
    }


def test_non_standard_marking_is_passed_to_llm():
    data = sequence_net(marking={"p1": 2}).to_llm_dict()
    assert data["marking"] == {"p1": 2}


def test_id_map_and_extras_are_not_passed_by_default():
    net = sequence_net(id_map={"p1": "orig"}, extras={"t1": {"description": "x"}})
    assert "id_map" not in net.to_llm_dict()
    assert "extras" not in net.to_llm_dict()
    assert net.to_llm_dict(include_extras=True)["extras"] == {"t1": {"description": "x"}}


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"arcs": [("p1", "p2")]}, "gleicher Art"),
        ({"arcs": [("p1", "t9")]}, "unbekannten Knoten"),
        ({"arcs": [("p1", "t1", 0), ("t1", "p2")]}, "Gewicht"),
        ({"start": "p2", "end": "p1"}, "eingehende Kanten"),
        ({"start": "t1"}, "Stellen des Netzes"),
        ({"transitions": {"p1": Transition(label="A")}}, "sowohl als Stelle"),
        ({"transitions": {"t1": Transition(label="A", subprocess="s1")}}, "Unterprozess"),
    ],
)
def test_invalid_structure_is_rejected(overrides, message):
    with pytest.raises(ValidationError, match=message):
        sequence_net(**overrides)
