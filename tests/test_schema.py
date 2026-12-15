"""Tests für die XSD-Prüfung mit kleinen, selbst geschriebenen BPMN- und YAWL-Dokumenten."""

import pytest

from src.validate.schema import SCHEMA_FILES, compact_errors, validate

# Sequenz mit XOR-Verzweigung: Start -> Prüfen -> (Annehmen | Ablehnen) -> Ende
BPMN = """<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="d1"
             targetNamespace="http://woped.org/llm-conversion">
  <process id="p1" isExecutable="false">
    <startEvent id="start"/>
    <task id="t1" name="Prüfen"/>
    <exclusiveGateway id="g1"/>
    <task id="t2" name="Annehmen"/>
    <task id="t3" name="Ablehnen"/>
    <exclusiveGateway id="g2"/>
    <endEvent id="end"/>
    <sequenceFlow id="f1" sourceRef="start" targetRef="t1"/>
    <sequenceFlow id="f2" sourceRef="t1" targetRef="g1"/>
    <sequenceFlow id="f3" sourceRef="g1" targetRef="t2"/>
    <sequenceFlow id="f4" sourceRef="g1" targetRef="t3"/>
    <sequenceFlow id="f5" sourceRef="t2" targetRef="g2"/>
    <sequenceFlow id="f6" sourceRef="t3" targetRef="g2"/>
    <sequenceFlow id="f7" sourceRef="g2" targetRef="end"/>
  </process>
</definitions>"""

# Dasselbe Netz in YAWL: "Prüfen" mit XOR-Split, Bedingung c1 vor dem Ende
YAWL = """<?xml version="1.0" encoding="UTF-8"?>
<specificationSet xmlns="http://www.yawlfoundation.org/yawlschema"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="4.0">
  <specification uri="test">
    <metaData/>
    <decomposition id="Net" isRootNet="true" xsi:type="NetFactsType">
      <processControlElements>
        <inputCondition id="i"><flowsInto><nextElementRef id="t1"/></flowsInto></inputCondition>
        <task id="t1">
          <name>Prüfen</name>
          <flowsInto><nextElementRef id="t2"/><predicate ordering="0">true()</predicate></flowsInto>
          <flowsInto><nextElementRef id="t3"/><isDefaultFlow/></flowsInto>
          <join code="xor"/><split code="xor"/>
        </task>
        <task id="t2"><name>Annehmen</name><flowsInto><nextElementRef id="c1"/></flowsInto>
          <join code="xor"/><split code="and"/></task>
        <task id="t3"><name>Ablehnen</name><flowsInto><nextElementRef id="c1"/></flowsInto>
          <join code="xor"/><split code="and"/></task>
        <condition id="c1"><flowsInto><nextElementRef id="o"/></flowsInto></condition>
        <outputCondition id="o"/>
      </processControlElements>
    </decomposition>
  </specification>
</specificationSet>"""


def test_schemas_are_present():
    for path in SCHEMA_FILES.values():
        assert path.exists(), path


@pytest.mark.parametrize("target, xml", [("bpmn", BPMN), ("yawl", YAWL)])
def test_valid_documents(target, xml):
    result = validate(xml, target)
    assert result.valid, result.errors
    assert result.errors == []


@pytest.mark.parametrize("target, xml", [("bpmn", BPMN), ("yawl", YAWL)])
def test_not_well_formed(target, xml):
    result = validate(xml.replace("</process>", "").replace("</decomposition>", ""), target)
    assert not result.well_formed and not result.valid
    assert result.errors and result.errors[0].startswith("Line ")


def test_wrong_target_is_rejected():
    assert not validate(BPMN, "yawl").schema_valid
    assert not validate(YAWL, "bpmn").schema_valid


def test_bpmn_unknown_element():
    result = validate(BPMN.replace('<task id="t2"', '<step id="t2"').replace(
        'name="Annehmen"/>', 'name="Annehmen"></step>'), "bpmn")
    assert result.well_formed and not result.schema_valid
    # Namensräume werden gekürzt, die Zeile bleibt erhalten
    assert any("step" in e and "{" not in e for e in result.errors), result.errors


def test_bpmn_dangling_reference():
    """sourceRef/targetRef sind IDREFs: ein Verweis auf ein fehlendes Element fällt auf."""
    result = validate(BPMN.replace('targetRef="end"', 'targetRef="ende"'), "bpmn")
    assert not result.schema_valid
    assert any("ende" in e for e in result.errors), result.errors


def test_bpmn_gateway_default_reference():
    xml = BPMN.replace('<exclusiveGateway id="g1"/>', '<exclusiveGateway id="g1" default="f9"/>')
    assert not validate(xml, "bpmn").schema_valid
    assert validate(xml.replace('default="f9"', 'default="f4"'), "bpmn").valid


def test_bpmn_missing_target_namespace():
    result = validate(BPMN.replace('targetNamespace="http://woped.org/llm-conversion"', ""), "bpmn")
    assert any("targetNamespace" in e for e in result.errors), result.errors


def test_yawl_join_before_flows_is_invalid():
    """Das Schema schreibt die Reihenfolge name, flowsInto, join, split vor."""
    xml = YAWL.replace(
        '<task id="t2"><name>Annehmen</name><flowsInto><nextElementRef id="c1"/></flowsInto>\n'
        '          <join code="xor"/>',
        '<task id="t2"><name>Annehmen</name><join code="xor"/><flowsInto><nextElementRef id="c1"/></flowsInto>\n'
        '          ',
    )
    assert xml != YAWL
    assert not validate(xml, "yawl").schema_valid


def test_yawl_flow_to_unknown_element():
    """keyref Flows_ToInnerKeyRef: nextElementRef muss auf ein Element des Netzes zeigen."""
    result = validate(YAWL.replace('<nextElementRef id="o"/>', '<nextElementRef id="x"/>'), "yawl")
    assert not result.schema_valid
    assert any("Flows_ToInnerKeyRef" in e for e in result.errors), result.errors


def test_yawl_missing_metadata():
    assert not validate(YAWL.replace("<metaData/>", ""), "yawl").schema_valid


def test_yawl_version_must_be_4():
    assert not validate(YAWL.replace('version="4.0"', 'version="2.2"'), "yawl").schema_valid


def test_entities_are_not_resolved(tmp_path):
    """Die LLM-Ausgabe ist nicht vertrauenswürdig: externe Entitäten werden nicht geladen."""
    secret = tmp_path / "secret.txt"
    secret.write_text("GEHEIM", encoding="utf-8")
    xml = BPMN.replace(
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE definitions [<!ENTITY x SYSTEM "file://{secret}">]>',
    ).replace('name="Prüfen"', 'name="&x;"')
    result = validate(xml, "bpmn")
    assert all("GEHEIM" not in e for e in result.errors)


def test_errors_are_deduplicated_and_limited():
    assert compact_errors(["a", "b", "a", "c"], max_errors=2) == ["a", "b", "... and 1 more errors"]
