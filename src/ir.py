"""Zwischenrepräsentation (IR) eines Workflownetzes.

Beide Parser (PNML und WoPeD-Next-JSON) liefern am Ende ein `Net`. Die IR enthält nur die
Prozesslogik: Stellen, Transitionen, Kanten, Beschriftungen, Anfangsmarkierung sowie Start- und
Endstelle. Layout-Informationen gibt es hier nicht mehr.

Semantik der Operatoren (`split` / `join` an einer Transition):
- nicht gesetzt (None): normale Petrinetz-Semantik, d. h. die Transition verbraucht aus *allen*
  Eingangsstellen und erzeugt in *allen* Ausgangsstellen (entspricht AND)
- "AND": explizit als WoPeD-AND-Operator modelliert (Verhalten wie oben)
- "XOR": WoPeD-XOR-Operator, d. h. es wird aus genau *einer* Eingangsstelle verbraucht (Join)
  bzw. in genau *eine* Ausgangsstelle erzeugt (Split)
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

Operator = Literal["AND", "XOR"]

# Kante als [Quelle, Ziel] oder, falls das Gewicht ungleich 1 ist, als [Quelle, Ziel, Gewicht].
Arc = tuple[str, str] | tuple[str, str, int]


class Transition(BaseModel):
    """Eine Transition der IR. `label=None` bedeutet: unbeschriftet (stiller Schritt, τ)."""

    label: str | None = None
    split: Operator | None = None
    join: Operator | None = None
    # Nur bei hierarchischer Übergabe von Unterprozessen: Schlüssel in `Net.subnets`.
    subprocess: str | None = None


class TransitionExtras(BaseModel):
    """Zusatzangaben, die die Prozesslogik nicht ändern.

    Sie werden in der IR mitgeführt, standardmäßig aber nicht an das LLM übergeben.
    """

    description: str | None = None
    resources: list[dict[str, Any]] = Field(default_factory=list)
    triggers: list[dict[str, Any]] = Field(default_factory=list)
    time: dict[str, Any] | None = None


class Net(BaseModel):
    id: str
    name: str | None = None
    start: str
    end: str
    places: dict[str, str | None]
    transitions: dict[str, Transition]
    arcs: list[Arc]
    marking: dict[str, int]
    # Kapazitätsgrenzen von Stellen (nur falls im Original gesetzt; in BPMN/YAWL nicht darstellbar).
    capacities: dict[str, int] = Field(default_factory=dict)
    # Unterprozesse bei hierarchischer Übergabe (bei flacher Einbettung leer).
    subnets: dict[str, Net] = Field(default_factory=dict)
    # Optionale Zusatzangaben je Transition (Ressourcen, Trigger, Zeiten).
    extras: dict[str, TransitionExtras] = Field(default_factory=dict)
    # Kurze ID -> Original-ID; wird für die semantische Prüfung gebraucht.
    id_map: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_structure(self) -> Net:
        """Prüft, ob das Netz ein strukturell gültiges Workflownetz ist."""
        overlap = self.places.keys() & self.transitions.keys()
        if overlap:
            raise ValueError(f"IDs sowohl als Stelle als auch als Transition vergeben: {sorted(overlap)}")

        for arc in self.arcs:
            src, tgt = arc[0], arc[1]
            for node in (src, tgt):
                if node not in self.places and node not in self.transitions:
                    raise ValueError(f"Kante {src}->{tgt} verweist auf unbekannten Knoten {node!r}")
            if (src in self.places) == (tgt in self.places):
                raise ValueError(f"Kante {src}->{tgt} verbindet zwei Knoten gleicher Art (kein Petrinetz)")
            if len(arc) == 3 and arc[2] < 1:
                raise ValueError(f"Kante {src}->{tgt} hat ungültiges Gewicht {arc[2]}")

        if self.start not in self.places or self.end not in self.places:
            raise ValueError("Start- und Endstelle müssen Stellen des Netzes sein")
        if self.preset(self.start):
            raise ValueError(f"Startstelle {self.start} hat eingehende Kanten")
        if self.postset(self.end):
            raise ValueError(f"Endstelle {self.end} hat ausgehende Kanten")

        for tid, transition in self.transitions.items():
            if transition.subprocess is not None and transition.subprocess not in self.subnets:
                raise ValueError(f"Transition {tid} verweist auf unbekannten Unterprozess {transition.subprocess!r}")
        return self

    # --- Hilfsfunktionen für spätere Stufen (z. B. semantische Prüfung) ---

    def preset(self, node: str) -> list[str]:
        """Alle Knoten mit einer Kante zu `node`."""
        return [arc[0] for arc in self.arcs if arc[1] == node]

    def postset(self, node: str) -> list[str]:
        """Alle Knoten, zu denen eine Kante von `node` führt."""
        return [arc[1] for arc in self.arcs if arc[0] == node]

    @staticmethod
    def weight(arc: Arc) -> int:
        return arc[2] if len(arc) == 3 else 1

    # --- Serialisierung für das LLM ---

    def to_llm_dict(self, include_extras: bool = False) -> dict[str, Any]:
        """Kompakte Darstellung für das Prompt.

        Mapping-Tabelle und Kapazitäten werden nie übergeben, Zusatzangaben nur auf Wunsch.
        Die Anfangsmarkierung erscheint nur, wenn sie vom Standard (eine Marke auf der
        Startstelle) abweicht.
        """
        data: dict[str, Any] = {"id": self.id}
        if self.name:
            data["name"] = self.name
        data["start"] = self.start
        data["end"] = self.end
        if self.marking != {self.start: 1}:
            data["marking"] = self.marking
        data["places"] = dict(self.places)
        data["transitions"] = {
            tid: t.model_dump(exclude_none=True) for tid, t in self.transitions.items()
        }
        data["arcs"] = [list(arc) for arc in self.arcs]
        if self.subnets:
            data["subnets"] = {
                sid: sub.to_llm_dict(include_extras) for sid, sub in self.subnets.items()
            }
        if include_extras:
            extras = {
                tid: e.model_dump(exclude_none=True, exclude_defaults=True)
                for tid, e in self.extras.items()
            }
            extras = {tid: e for tid, e in extras.items() if e}
            if extras:
                data["extras"] = extras
        return data

    def to_llm_json(self, include_extras: bool = False) -> str:
        return json.dumps(self.to_llm_dict(include_extras), ensure_ascii=False)
