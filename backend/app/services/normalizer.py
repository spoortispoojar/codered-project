"""Pure normalization utilities converting Neo4j records into deduplicated graph payloads."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
import math
from typing import Any, Iterable, Literal, Optional

from app.models.graph_models import GraphEdge, GraphNode

HIERARCHY_REL_TYPES: frozenset[str] = frozenset(
    {
        "CONTAINS",
        "DEFINES_FUNCTION",
        "DEFINES_VARIABLE",
        "HAS_FIELD",
        "HAS_COLUMN",
        "HAS_MEMBER",
        "BELONGS_TO",
        "PART_OF",
        "PARENT_OF",
        "OWNS",
    }
)
HIERARCHY_PREFIXES: tuple[str, ...] = ("HAS_", "CONTAINS_", "DEFINES_")

LEVEL_1_LABELS: frozenset[str] = frozenset(
    {"Application", "System", "Domain", "Subsystem", "ModuleGroup", "EnterpriseApp"}
)
LEVEL_2_LABELS: frozenset[str] = frozenset(
    {
        "Program",
        "CobolProgram",
        "DatabaseTable",
        "Table",
        "BusinessRule",
        "Rule",
        "Job",
        "Service",
        "BatchJob",
        "Dataset",
    }
)
LEVEL_3_LABELS: frozenset[str] = frozenset(
    {
        "Function",
        "Paragraph",
        "Procedure",
        "Subroutine",
        "Method",
        "Variable",
        "Field",
        "Column",
        "Copybook",
    }
)

ABSTRACTION_LEVELS: dict[str, str] = {
    "Application": "application",
    "Program": "program",
    "Function": "function",
    "Variable": "variable",
    "DatabaseTable": "database",
    "Field": "field",
    "BusinessRule": "business_rule",
}


def sanitize_neo4j_value(value: Any) -> Any:
    """Recursively convert Neo4j temporal, spatial, and collection types into JSON-safe values."""
    if value is None or isinstance(value, (bool, int, str)):
        return value

    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)

    if isinstance(value, Decimal):
        float_val = float(value)
        return float_val if math.isfinite(float_val) else str(value)

    if isinstance(value, (bytes, bytearray)):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.hex()

    # Neo4j temporal types (neo4j.time.Date, Time, DateTime, Duration) expose iso_format().
    iso_format = getattr(value, "iso_format", None)
    if callable(iso_format):
        return iso_format()

    if isinstance(value, (datetime, date, time)):
        return value.isoformat()

    if isinstance(value, timedelta):
        return value.total_seconds()

    # Neo4j spatial Point / CartesianPoint / WGS84Point expose srid and coordinate attributes.
    if hasattr(value, "srid") and (hasattr(value, "x") or hasattr(value, "longitude")):
        point_dict: dict[str, Any] = {"srid": int(value.srid)}
        if hasattr(value, "longitude") and hasattr(value, "latitude"):
            point_dict["longitude"] = float(value.longitude)
            point_dict["latitude"] = float(value.latitude)
            if getattr(value, "height", None) is not None:
                point_dict["height"] = float(value.height)
        elif hasattr(value, "x") and hasattr(value, "y"):
            point_dict["x"] = float(value.x)
            point_dict["y"] = float(value.y)
            if getattr(value, "z", None) is not None:
                point_dict["z"] = float(value.z)
        return point_dict

    if isinstance(value, dict):
        return {str(k): sanitize_neo4j_value(v) for k, v in value.items()}

    if isinstance(value, (list, tuple, set, frozenset)):
        return [sanitize_neo4j_value(item) for item in value]

    return str(value)


def classify_relationship(rel_type: str) -> Literal["hierarchy", "dependency"]:
    """Classify a relationship type as structural hierarchy or behavioral/data dependency."""
    normalized = rel_type.strip().upper()
    if normalized in HIERARCHY_REL_TYPES or normalized.startswith(HIERARCHY_PREFIXES):
        return "hierarchy"
    return "dependency"


def infer_abstraction_level(labels: Iterable[str]) -> int:
    """Infer enterprise abstraction tier (1=Architecture, 2=Component, 3=Granular)."""
    label_set = set(labels)
    if label_set & LEVEL_1_LABELS:
        return 1
    if label_set & LEVEL_3_LABELS:
        return 3
    if label_set & LEVEL_2_LABELS:
        return 2
    return 2


def _extract_element_id(obj: Any) -> Optional[str]:
    """Extract Neo4j 5 element_id or fallback legacy id as a string."""
    element_id = getattr(obj, "element_id", None)
    if element_id is not None:
        return str(element_id)
    legacy_id = getattr(obj, "id", None)
    if legacy_id is not None and not isinstance(legacy_id, str):
        return str(legacy_id)
    if isinstance(legacy_id, str) and legacy_id.strip():
        return legacy_id.strip()
    return None


def _extract_properties(obj: Any) -> dict[str, Any]:
    """Extract and sanitize properties from a Neo4j Node/Relationship or mapping."""
    if hasattr(obj, "items") and callable(obj.items):
        raw = dict(obj.items())
    elif hasattr(obj, "_properties") and isinstance(obj._properties, dict):
        raw = dict(obj._properties)
    else:
        raw = {}
    return {str(k): sanitize_neo4j_value(v) for k, v in raw.items()}


def _resolve_node_id(
    labels: list[str],
    properties: dict[str, Any],
    neo4j_element_id: Optional[str],
) -> tuple[str, Literal["domain", "composite", "element_id"]]:
    """Resolve a stable node ID prioritizing domain IDs over internal Neo4j element IDs."""
    domain_id = properties.get("id")
    if domain_id is not None and str(domain_id).strip():
        return str(domain_id).strip(), "domain"

    for composite_key in ("uid", "uuid", "qualified_name", "full_name"):
        val = properties.get(composite_key)
        if val is not None and str(val).strip():
            return str(val).strip(), "composite"

    if neo4j_element_id:
        return neo4j_element_id, "element_id"

    primary_label = labels[0] if labels else "Node"
    fallback_name = properties.get("name") or properties.get("title") or "unknown"
    return f"{primary_label}:{fallback_name}", "composite"


def _resolve_display_label(labels: list[str], properties: dict[str, Any], node_id: str) -> str:
    """Choose a human-friendly display label for a node."""
    for key in ("name", "title", "rule_code", "id"):
        val = properties.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    if labels:
        return labels[0]
    return node_id


def normalize_node(node: Any) -> GraphNode:
    """Convert a Neo4j Node object into a normalized GraphNode."""
    labels = sorted(str(lbl) for lbl in getattr(node, "labels", ()))
    properties = _extract_properties(node)
    neo4j_element_id = _extract_element_id(node)
    node_id, source_id_type = _resolve_node_id(labels, properties, neo4j_element_id)
    display_label = _resolve_display_label(labels, properties, node_id)

    return GraphNode(
        id=node_id,
        neo4j_element_id=neo4j_element_id,
        source_id_type=source_id_type,
        labels=labels,
        display_label=display_label,
        properties=properties,
        abstraction_level=infer_abstraction_level(labels),
        level=next(
            (ABSTRACTION_LEVELS[label] for label in labels if label in ABSTRACTION_LEVELS),
            None,
        ),
    )


def _is_neo4j_node(obj: Any) -> bool:
    """Detect Neo4j Node instances and compatible test doubles."""
    return hasattr(obj, "labels") and (hasattr(obj, "element_id") or hasattr(obj, "items"))


def _is_neo4j_relationship(obj: Any) -> bool:
    """Detect Neo4j Relationship instances and compatible test doubles."""
    return (
        hasattr(obj, "type")
        and hasattr(obj, "start_node")
        and hasattr(obj, "end_node")
    )


def _is_neo4j_path(obj: Any) -> bool:
    """Detect Neo4j Path instances and compatible test doubles."""
    return hasattr(obj, "nodes") and hasattr(obj, "relationships")


class GraphAccumulator:
    """Collects and deduplicates normalized nodes and edges across multiple Neo4j records."""

    def __init__(self) -> None:
        self.nodes_by_id: dict[str, GraphNode] = {}
        self.edges_by_id: dict[str, GraphEdge] = {}
        self._seen_triples: dict[tuple[str, str, str], Optional[str]] = {}

    def add_node(self, node_obj: Any) -> GraphNode:
        """Normalize and store a node if not already present."""
        normalized = normalize_node(node_obj)
        if normalized.id not in self.nodes_by_id:
            self.nodes_by_id[normalized.id] = normalized
        return self.nodes_by_id[normalized.id]

    def add_relationship(self, rel_obj: Any) -> GraphEdge:
        """Normalize endpoint nodes and store a deduplicated relationship."""
        start_node = self.add_node(rel_obj.start_node)
        end_node = self.add_node(rel_obj.end_node)

        rel_type = str(rel_obj.type)
        properties = _extract_properties(rel_obj)
        neo4j_element_id = _extract_element_id(rel_obj)

        explicit_id = properties.get("id")
        if explicit_id is not None and str(explicit_id).strip():
            edge_id = str(explicit_id).strip()
        else:
            triple = (start_node.id, rel_type, end_node.id)
            base_id = f"{start_node.id}--{rel_type}--{end_node.id}"
            first_elem_id = self._seen_triples.get(triple)
            if triple not in self._seen_triples:
                self._seen_triples[triple] = neo4j_element_id
                edge_id = base_id
            elif first_elem_id == neo4j_element_id or neo4j_element_id is None:
                edge_id = base_id
            else:
                edge_id = f"{base_id}#{neo4j_element_id}"

        if edge_id not in self.edges_by_id:
            self.edges_by_id[edge_id] = GraphEdge(
                id=edge_id,
                neo4j_element_id=neo4j_element_id,
                source=start_node.id,
                target=end_node.id,
                type=rel_type,
                category=classify_relationship(rel_type),
                properties=properties,
            )
        return self.edges_by_id[edge_id]

    def add_value(self, value: Any) -> None:
        """Recursively extract nodes, relationships, and paths from arbitrary Neo4j record values."""
        if value is None:
            return
        if _is_neo4j_path(value):
            for node in value.nodes:
                self.add_node(node)
            for rel in value.relationships:
                self.add_relationship(rel)
            return
        if _is_neo4j_relationship(value):
            self.add_relationship(value)
            return
        if _is_neo4j_node(value):
            self.add_node(value)
            return
        if isinstance(value, dict):
            for nested in value.values():
                self.add_value(nested)
            return
        if isinstance(value, (list, tuple, set)):
            for item in value:
                self.add_value(item)

    def build(self) -> tuple[list[GraphNode], list[GraphEdge]]:
        """Return deduplicated lists of normalized nodes and edges."""
        return list(self.nodes_by_id.values()), list(self.edges_by_id.values())


def normalize_records(records: Iterable[Any]) -> tuple[list[GraphNode], list[GraphEdge]]:
    """Normalize an iterable of Neo4j Record or mapping objects into deduplicated nodes and edges."""
    acc = GraphAccumulator()
    for record in records:
        if hasattr(record, "values") and callable(record.values):
            for val in record.values():
                acc.add_value(val)
        elif isinstance(record, (list, tuple)):
            for val in record:
                acc.add_value(val)
        else:
            acc.add_value(record)
    return acc.build()
