"""Gemeinsamer Teil von Stufe 1 (regelbasierte Verschlankung).

Die Parser übersetzen ihr jeweiliges Eingabeformat nur in ein `RawNet` (Original-IDs, keine
Layoutdaten). `build_ir` erzeugt daraus die IR. Dabei passiert für beide Formate dasselbe:
- Unterprozesse flach einbetten oder hierarchisch übergeben
- Start- und Endstelle bestimmen
- Beschriftungen bereinigen
- IDs auf die Form p1, t1, … kürzen und eine Mapping-Tabelle anlegen
"""

from __future__ import annotations

import unicodedata
from collections import deque
from dataclasses import dataclass, field
from typing import Literal

from src.ir import Net, Operator, Transition, TransitionExtras

SubprocessMode = Literal["flat", "hierarchical"]


@dataclass
class RawTransition:
    label: str | None
    split: Operator | None = None
    join: Operator | None = None
    subnet_id: str | None = None  # gesetzt, wenn die Transition ein Unterprozess ist
    extras: TransitionExtras = field(default_factory=TransitionExtras)


@dataclass
class RawNet:
    """Netz mit Original-IDs, so wie es der Parser gelesen hat."""

    id: str
    name: str | None
    places: dict[str, str | None]
    transitions: dict[str, RawTransition]
    arcs: list[tuple[str, str, int]]  # (Quelle, Ziel, Gewicht)
    marking: dict[str, int] = field(default_factory=dict)
    capacities: dict[str, int] = field(default_factory=dict)
    subnets: dict[str, RawNet] = field(default_factory=dict)


def clean_label(text: str | None) -> str | None:
    """Bereinigt eine Beschriftung, ohne sie inhaltlich zu verändern.

    Zeilenumbrüche, Tabs und sonstige Leerraumzeichen werden zu einem Leerzeichen,
    unsichtbare Steuer- und Formatzeichen werden entfernt. Leere Beschriftungen ergeben None.
    """
    if text is None:
        return None
    text = " ".join(text.split())
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))
    return text or None


def build_ir(raw: RawNet, subprocess_mode: SubprocessMode = "flat") -> Net:
    if subprocess_mode == "flat":
        return _to_ir(_flatten(raw, set()), {})
    subnets = {
        sub_id: build_ir(sub, subprocess_mode) for sub_id, sub in raw.subnets.items()
    }
    return _to_ir(raw, subnets)


# --- Unterprozesse ---


def _flatten(raw: RawNet, resolving: set[str]) -> RawNet:
    """Ersetzt jede Unterprozess-Transition durch den Inhalt ihres Unternetzes.

    Annahme: Die Unterprozess-Transition hat genau eine Eingangs- und eine Ausgangsstelle.
    Die Startstelle des Unternetzes wird mit der Eingangsstelle verschmolzen, die Endstelle
    mit der Ausgangsstelle. So entspricht das Verhalten dem Aufruf des Unterprozesses.
    Elemente des Unternetzes erhalten die Original-ID "<Unterprozess-ID>/<Element-ID>".
    """
    places = dict(raw.places)
    transitions = dict(raw.transitions)
    arcs = list(raw.arcs)
    capacities = dict(raw.capacities)

    for sp_id, sp in raw.transitions.items():
        if sp.subnet_id is None:
            continue
        if sp.subnet_id in resolving:
            raise ValueError(f"Unterprozess {sp_id} bindet sich rekursiv selbst ein")
        if sp.subnet_id not in raw.subnets:
            raise ValueError(f"Unterprozess {sp_id}: Unternetz {sp.subnet_id!r} fehlt in der Datei")
        sub = _flatten(raw.subnets[sp.subnet_id], resolving | {sp.subnet_id})
        sub_start, sub_end = _find_start_end(sub)

        inputs = [a for a in arcs if a[1] == sp_id]
        outputs = [a for a in arcs if a[0] == sp_id]
        if len(inputs) != 1 or len(outputs) != 1:
            raise ValueError(
                f"Unterprozess {sp_id} braucht genau eine Eingangs- und eine Ausgangsstelle "
                f"(gefunden: {len(inputs)} bzw. {len(outputs)})"
            )
        parent_in, parent_out = inputs[0][0], outputs[0][1]

        def rename(node: str) -> str:
            if node == sub_start:
                return parent_in
            if node == sub_end:
                return parent_out
            return f"{sp_id}/{node}"

        del transitions[sp_id]
        arcs = [a for a in arcs if sp_id not in (a[0], a[1])]
        for pid, label in sub.places.items():
            if pid in (sub_start, sub_end):
                # Beschriftung des Elternnetzes hat Vorrang, sonst die des Unternetzes.
                target = rename(pid)
                places[target] = places[target] or label
            else:
                places[rename(pid)] = label
        for pid, cap in sub.capacities.items():
            capacities.setdefault(rename(pid), cap)
        for tid, t in sub.transitions.items():
            transitions[rename(tid)] = t
        arcs.extend((rename(s), rename(t), w) for s, t, w in sub.arcs)

    return RawNet(
        id=raw.id,
        name=raw.name,
        places=places,
        transitions=transitions,
        arcs=arcs,
        marking=dict(raw.marking),
        capacities=capacities,
    )


# --- Start/Ende und ID-Kürzung ---


def _find_start_end(raw: RawNet) -> tuple[str, str]:
    """Start = einzige Stelle ohne eingehende Kanten, Ende = einzige Stelle ohne ausgehende."""
    targets = {a[1] for a in raw.arcs}
    sources = {a[0] for a in raw.arcs}
    starts = [p for p in raw.places if p not in targets]
    ends = [p for p in raw.places if p not in sources]
    if len(starts) != 1 or len(ends) != 1:
        raise ValueError(
            f"Netz {raw.id!r} ist kein Workflownetz: erwartet genau eine Start- und eine "
            f"Endstelle, gefunden Start={starts}, Ende={ends}"
        )
    return starts[0], ends[0]


def _traversal_order(raw: RawNet, start: str) -> list[str]:
    """Knoten in Breitensuche ab der Startstelle (Kanten in Dateireihenfolge).

    Dadurch werden die kurzen IDs entlang des Ablaufs vergeben und hängen nicht davon ab,
    in welcher Reihenfolge der Editor die Elemente gespeichert hat. Nicht erreichbare Knoten
    folgen am Ende in Dateireihenfolge.
    """
    successors: dict[str, list[str]] = {}
    for src, tgt, _ in raw.arcs:
        successors.setdefault(src, []).append(tgt)
    order, seen, queue = [], {start}, deque([start])
    while queue:
        node = queue.popleft()
        order.append(node)
        for nxt in successors.get(node, []):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    order += [n for n in [*raw.places, *raw.transitions] if n not in seen]
    return order


def _to_ir(raw: RawNet, subnets: dict[str, Net]) -> Net:
    for src, tgt, _ in raw.arcs:
        for node in (src, tgt):
            if node not in raw.places and node not in raw.transitions:
                raise ValueError(f"Kante {src}->{tgt} verweist auf unbekannten Knoten {node!r}")
    start, end = _find_start_end(raw)

    order = _traversal_order(raw, start)
    short: dict[str, str] = {}
    for node in order:
        prefix = "p" if node in raw.places else "t"
        short[node] = f"{prefix}{sum(1 for v in short.values() if v[0] == prefix) + 1}"
    position = {node: i for i, node in enumerate(order)}
    raw_arcs = sorted(raw.arcs, key=lambda a: (position[a[0]], position[a[1]]))

    # Unterprozesse (nur hierarchisch) bekommen die kurzen IDs s1, s2, …
    sub_short = {orig: f"s{i}" for i, orig in enumerate(subnets, start=1)}

    places = {short[p]: clean_label(label) for p, label in raw.places.items()}
    transitions = {}
    extras = {}
    for tid, t in raw.transitions.items():
        transitions[short[tid]] = Transition(
            label=clean_label(t.label),
            split=t.split,
            join=t.join,
            subprocess=sub_short[t.subnet_id] if t.subnet_id else None,
        )
        if t.extras != TransitionExtras():
            extras[short[tid]] = t.extras

    # Ohne Marke im Original gilt die Standardmarkierung eines Workflownetzes: [start].
    marking = {short[p]: n for p, n in raw.marking.items() if n > 0} or {short[start]: 1}

    id_map = {s: o for o, s in short.items()} | {s: o for o, s in sub_short.items()}
    return Net(
        id=raw.id,
        name=clean_label(raw.name),
        start=short[start],
        end=short[end],
        places=_sorted_ids(places),
        transitions=_sorted_ids(transitions),
        arcs=[
            (short[s], short[t]) if w == 1 else (short[s], short[t], w)
            for s, t, w in raw_arcs
        ],
        marking=marking,
        capacities={short[p]: c for p, c in raw.capacities.items()},
        subnets={sub_short[o]: n for o, n in subnets.items()},
        extras=extras,
        id_map=id_map,
    )


def _sorted_ids(d: dict) -> dict:
    """Sortiert nach der Zahl in der kurzen ID (p2 vor p10)."""
    return dict(sorted(d.items(), key=lambda item: int(item[0][1:])))
