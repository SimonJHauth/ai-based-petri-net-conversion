# Offizielle Schemas (unverändert)

Die Dateien werden nicht verändert. Herkunft (abgerufen am 09.12.2026):

## BPMN 2.0 (`bpmn/`)

OMG BPMN 2.0, Version 20100524 (Quelle: https://www.omg.org/spec/BPMN/20100501/).
`BPMN20.xsd` bindet `Semantic.xsd` und `BPMNDI.xsd` ein, diese wiederum `DI.xsd` und `DC.xsd`.

Die OMG-Seite blockiert automatische Downloads (Cloudflare). Die Dateien stammen deshalb aus dem
Camunda-Repository, das sie unverändert mitliefert:
`github.com/camunda/camunda-bpm-platform`, `engine/src/main/resources/org/camunda/bpm/engine/impl/bpmn/parser/`.
Gegenprobe: Die zweite Kopie in Camunda (`model-api/bpmn-model/...`) unterscheidet sich nur in
Leerraum. Die Kopie in Flowable enthält dagegen herstellerspezifische Zusätze (`skipExpression`)
und wurde deshalb nicht verwendet.

| Datei | SHA-256 |
|---|---|
| BPMN20.xsd | 4c5e3d2c8e14c9e51cd0fc9f857ab9f53d761d04ba405be0e652efe8953204a7 |
| Semantic.xsd | ed3de80c0e15e9dec5882efb7d590390d561bf93271a6dc577e383f6774f4684 |
| BPMNDI.xsd | 1bfaab6a1e3b4184055100b15d1404e3414601fd47768feb7e932b4cd49fe77f |
| DI.xsd | 62fa0d89138ac5de62152061be07c899a74e7b983c0486dc6803113e1a5f94a2 |
| DC.xsd | b325cd3c0d03628d5a4e10f78a1e8816b4344a2b35c459b4f5ca1a9c71097590 |

**Offen:** Byte-Vergleich mit den Dateien direkt von omg.org (im Browser herunterladen und mit
`shasum -a 256` prüfen).

## YAWL 4.0 (`yawl/`)

`YAWL_Schema4.0.xsd` aus dem offiziellen Repository der YAWL Foundation:
`github.com/yawlfoundation/yawl`, Datei `schema/YAWL_Schema4.0.xsd`,
Commit `616fa7ecd54388dd5aedf1d804406dccaa6cf302`. Keine weiteren Abhängigkeiten.
