"""Unit tests for Neo4j record normalization, stable IDs, deduplication, and serialization."""

from datetime import datetime, timezone
from decimal import Decimal
import json
from typing import Any, Optional

from neo4j.spatial import CartesianPoint, WGS84Point
from neo4j.time import Date, DateTime, Duration, Time

from app.services.normalizer import (
    classify_relationship,
    infer_abstraction_level,
    normalize_records,
    sanitize_neo4j_value,
)


class FakeNode:
    """Minimal test double matching Neo4j Node attributes."""

    def __init__(
        self,
        labels: list[str],
        properties: dict[str, Any],
        element_id: Optional[str] = None,
    ) -> None:
        self.labels = frozenset(labels)
        self._properties = dict(properties)
        self.element_id = element_id

    def items(self):
        return self._properties.items()


class FakeRelationship:
    """Minimal test double matching Neo4j Relationship attributes."""

    def __init__(
        self,
        rel_type: str,
        start_node: FakeNode,
        end_node: FakeNode,
        properties: Optional[dict[str, Any]] = None,
        element_id: Optional[str] = None,
    ) -> None:
        self.type = rel_type
        self.start_node = start_node
        self.end_node = end_node
        self._properties = dict(properties or {})
        self.element_id = element_id

    def items(self):
        return self._properties.items()


class FakePath:
    """Minimal test double matching Neo4j Path attributes."""

    def __init__(self, nodes: list[FakeNode], relationships: list[FakeRelationship]) -> None:
        self.nodes = tuple(nodes)
        self.relationships = tuple(relationships)


class FakeRecord:
    """Minimal test double matching Neo4j Record values()."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def values(self):
        return self._data.values()


def test_stable_node_id_resolution_priority() -> None:
    n_domain = FakeNode(["Program"], {"id": "prog:BILLCALC", "name": "BILLCALC"}, element_id="4:abc:1")
    n_composite = FakeNode(
        ["Function"],
        {"qualified_name": "BILLCALC.CALC_LATE_FEE", "name": "CALC_LATE_FEE"},
        element_id="4:abc:2",
    )
    n_element = FakeNode(["Variable"], {"name": "WS-TEMP"}, element_id="4:abc:3")
    n_fallback = FakeNode(["Field"], {"name": "AMT"}, element_id=None)

    nodes, _ = normalize_records([FakeRecord({"a": n_domain, "b": n_composite, "c": n_element, "d": n_fallback})])
    by_label = {n.display_label: n for n in nodes}

    assert by_label["BILLCALC"].id == "prog:BILLCALC"
    assert by_label["BILLCALC"].source_id_type == "domain"
    assert by_label["BILLCALC"].neo4j_element_id == "4:abc:1"

    assert by_label["CALC_LATE_FEE"].id == "BILLCALC.CALC_LATE_FEE"
    assert by_label["CALC_LATE_FEE"].source_id_type == "composite"

    assert by_label["WS-TEMP"].id == "4:abc:3"
    assert by_label["WS-TEMP"].source_id_type == "element_id"

    assert by_label["AMT"].id == "Field:AMT"
    assert by_label["AMT"].source_id_type == "composite"


def test_deduplication_across_overlapping_paths_and_parallel_edges() -> None:
    app_node = FakeNode(["Application"], {"id": "app:billing", "name": "Billing"}, element_id="4:1:0")
    prog_node = FakeNode(["Program"], {"id": "prog:BILLCALC", "name": "BILLCALC"}, element_id="4:1:1")
    tbl_node = FakeNode(["DatabaseTable"], {"id": "tbl:INV", "name": "INVOICE_HEADER"}, element_id="4:1:2")

    rel_contains = FakeRelationship("CONTAINS", app_node, prog_node, element_id="5:1:10")
    rel_reads_1 = FakeRelationship(
        "READS", prog_node, tbl_node, properties={"line": 120}, element_id="5:1:20"
    )
    # Exact same relationship returned in a second path -> must deduplicate.
    rel_reads_1_dup = FakeRelationship(
        "READS", prog_node, tbl_node, properties={"line": 120}, element_id="5:1:20"
    )
    # Different relationship of the same type between same nodes -> must be preserved.
    rel_reads_2 = FakeRelationship(
        "READS", prog_node, tbl_node, properties={"line": 340}, element_id="5:1:21"
    )

    path1 = FakePath([app_node, prog_node, tbl_node], [rel_contains, rel_reads_1])
    path2 = FakePath([prog_node, tbl_node], [rel_reads_1_dup, rel_reads_2])

    nodes, edges = normalize_records([FakeRecord({"p1": path1}), FakeRecord({"p2": path2})])

    assert len(nodes) == 3
    assert {n.id for n in nodes} == {"app:billing", "prog:BILLCALC", "tbl:INV"}

    assert len(edges) == 3
    edge_ids = {e.id for e in edges}
    assert "app:billing--CONTAINS--prog:BILLCALC" in edge_ids
    assert "prog:BILLCALC--READS--tbl:INV" in edge_ids
    assert "prog:BILLCALC--READS--tbl:INV#5:1:21" in edge_ids


def test_relationship_classification_and_abstraction_levels() -> None:
    assert classify_relationship("CONTAINS") == "hierarchy"
    assert classify_relationship("DEFINES_FUNCTION") == "hierarchy"
    assert classify_relationship("HAS_FIELD") == "hierarchy"
    assert classify_relationship("CALLS") == "dependency"
    assert classify_relationship("READS") == "dependency"
    assert classify_relationship("WRITES") == "dependency"
    assert classify_relationship("USES_VARIABLE") == "dependency"
    assert classify_relationship("ENFORCES") == "dependency"
    assert classify_relationship("GOVERNS") == "dependency"

    assert infer_abstraction_level(["Application"]) == 1
    assert infer_abstraction_level(["Program"]) == 2
    assert infer_abstraction_level(["DatabaseTable"]) == 2
    assert infer_abstraction_level(["BusinessRule"]) == 2
    assert infer_abstraction_level(["Function"]) == 3
    assert infer_abstraction_level(["Variable"]) == 3
    assert infer_abstraction_level(["Field"]) == 3
    assert infer_abstraction_level(["CustomUnknownLabel"]) == 2


def test_safe_json_serialization_temporal_spatial_and_special_types() -> None:
    node = FakeNode(
        ["Program"],
        {
            "id": "prog:DATE_TEST",
            "name": "DATE_TEST",
            "created_date": Date(2026, 12, 11),
            "created_time": Time(15, 30, 0),
            "updated_at": DateTime(2026, 12, 11, 15, 30, 0),
            "ttl": Duration(hours=2, minutes=15),
            "py_dt": datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
            "cartesian_2d": CartesianPoint([10.5, 20.25]),
            "cartesian_3d": CartesianPoint([1.0, 2.0, 3.0]),
            "geo_point": WGS84Point([77.5946, 12.9716, 920.0]),
            "cost": Decimal("42.75"),
            "raw_bytes": b"COBOL-OK",
            "tags": {"billing", "core"},
            "bad_float": float("inf"),
        },
        element_id="4:99:1",
    )

    nodes, _ = normalize_records([FakeRecord({"n": node})])
    props = nodes[0].properties

    # Ensure entire payload serializes cleanly via standard json.dumps
    serialized = json.dumps(nodes[0].model_dump())
    assert "DATE_TEST" in serialized

    assert props["created_date"] == "2026-12-11"
    assert props["created_time"].startswith("15:30:00")
    assert props["updated_at"].startswith("2026-12-11T15:30:00")
    assert props["ttl"] == "PT2H15M"
    assert props["cartesian_2d"] == {"srid": 7203, "x": 10.5, "y": 20.25}
    assert props["cartesian_3d"] == {"srid": 9157, "x": 1.0, "y": 2.0, "z": 3.0}
    assert props["geo_point"]["longitude"] == 77.5946
    assert props["geo_point"]["latitude"] == 12.9716
    assert props["geo_point"]["height"] == 920.0
    assert props["cost"] == 42.75
    assert props["raw_bytes"] == "COBOL-OK"
    assert sorted(props["tags"]) == ["billing", "core"]
    assert props["bad_float"] == "inf"
    assert sanitize_neo4j_value(b"\xff\xfe") == "fffe"
