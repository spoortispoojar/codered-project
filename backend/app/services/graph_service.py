"""Bounded read-only navigation operations for the enterprise knowledge graph."""

from __future__ import annotations

from typing import Any, Literal, Optional

from app.models.graph_models import GraphEdge, GraphMeta, GraphResponse
from app.services.neo4j_service import Neo4jService
from app.services.normalizer import normalize_records

NODE_LABELS: frozenset[str] = frozenset(
    {"Application", "Program", "Function", "Variable", "DatabaseTable", "Field", "BusinessRule"}
)
RELATIONSHIP_TYPES: frozenset[str] = frozenset(
    {"CONTAINS", "CALLS", "READS", "WRITES", "DEPENDS_ON", "IMPLEMENTS", "USES"}
)

_DRILLDOWN_RELATIONSHIPS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "Application": (("CONTAINS", "DEPENDS_ON"), ("DEPENDS_ON",)),
    "Program": (("CONTAINS", "CALLS", "READS", "WRITES"), ("CALLS",)),
    "Function": (("CALLS", "READS", "WRITES", "USES", "IMPLEMENTS"), ("CALLS",)),
    "Variable": ((), ()),
    "DatabaseTable": (("CONTAINS",), ("READS", "WRITES")),
    "Field": ((), ("READS", "WRITES", "DEPENDS_ON")),
    "BusinessRule": (("DEPENDS_ON",), ("IMPLEMENTS", "CONTAINS")),
}


class GraphService:
    """Runs bounded Cypher reads and converts Neo4j records to shared graph models."""

    def __init__(self, neo4j_service: Neo4jService) -> None:
        self._neo4j_service = neo4j_service

    @staticmethod
    def _build_response(
        records: list[Any],
        elapsed_ms: float,
        limit: int,
        focal_node_id: Optional[str] = None,
    ) -> GraphResponse:
        """Normalize at most `limit` rows and report whether an extra row was found."""
        selected = records[:limit]
        nodes, edges = normalize_records(selected)
        if focal_node_id is not None:
            for edge in edges:
                if edge.source == focal_node_id:
                    edge.direction = "outgoing"
                elif edge.target == focal_node_id:
                    edge.direction = "incoming"

        has_more = len(records) > limit
        return GraphResponse(
            nodes=nodes,
            edges=edges,
            meta=GraphMeta(
                total_nodes=len(nodes),
                total_edges=len(edges),
                truncated=has_more,
                has_more=has_more,
                limit=limit,
                elapsed_ms=elapsed_ms,
            ),
        )

    @staticmethod
    def _fetch_limit(limit: int) -> int:
        return limit + 1

    @staticmethod
    def _drilldown_match_conditions() -> str:
        outgoing = " OR ".join(
            f"('{label}' IN labels(n) AND type(r) IN ${label.lower()}_outgoing)"
            for label in _DRILLDOWN_RELATIONSHIPS
        )
        incoming = " OR ".join(
            f"('{label}' IN labels(n) AND type(r) IN ${label.lower()}_incoming)"
            for label in _DRILLDOWN_RELATIONSHIPS
        )
        return (
            f"((startNode(r) = n AND ({outgoing})) OR "
            f"(endNode(r) = n AND ({incoming})))"
        )

    def overview(
        self,
        limit: int,
        application_id: Optional[str] = None,
        labels: Optional[list[str]] = None,
        relationship_types: Optional[list[str]] = None,
    ) -> GraphResponse:
        """Return applications with bounded, immediate containment/dependency edges."""
        query = (
            "MATCH (a:Application) "
            "WHERE $application_id IS NULL OR a.id = $application_id "
            "OPTIONAL MATCH (a)-[r]-(n) "
            "WHERE r IS NULL OR ("
            "((type(r) = 'CONTAINS' AND startNode(r) = a) OR "
            "(type(r) = 'DEPENDS_ON' AND 'Application' IN labels(n))) "
            "AND ($relationship_types IS NULL OR type(r) IN $relationship_types) "
            "AND ($labels IS NULL OR any(lbl IN labels(n) WHERE lbl IN $labels))"
            ") "
            "RETURN a, r, n "
            "ORDER BY a.id, n.id, type(r) "
            "LIMIT $fetch_limit"
        )
        records, elapsed_ms = self._neo4j_service.execute_read(
            query,
            {
                "application_id": application_id,
                "labels": labels,
                "relationship_types": relationship_types,
                "fetch_limit": self._fetch_limit(limit),
            },
        )
        return self._build_response(records, elapsed_ms, limit)

    def drilldown(
        self,
        node_id: str,
        limit: int,
        labels: Optional[list[str]] = None,
        relationship_types: Optional[list[str]] = None,
    ) -> Optional[GraphResponse]:
        """Return a node and its immediate semantically relevant connections."""
        relationship_filters: dict[str, list[str]] = {}
        for label, (outgoing, incoming) in _DRILLDOWN_RELATIONSHIPS.items():
            allowed_types = set(outgoing) | set(incoming)
            if relationship_types is not None:
                allowed_types &= set(relationship_types)
            relationship_filters[f"{label.lower()}_outgoing"] = [
                rel_type for rel_type in outgoing if rel_type in allowed_types
            ]
            relationship_filters[f"{label.lower()}_incoming"] = [
                rel_type for rel_type in incoming if rel_type in allowed_types
            ]
        query = (
            "MATCH (n) WHERE n.id = $node_id "
            "OPTIONAL MATCH (n)-[r]-(m) "
            "WHERE r IS NULL OR ("
            f"{self._drilldown_match_conditions()} "
            "AND ($labels IS NULL OR any(lbl IN labels(m) WHERE lbl IN $labels))"
            ") "
            "RETURN n, r, m "
            "ORDER BY m.id, type(r), startNode(r).id "
            "LIMIT $fetch_limit"
        )
        records, elapsed_ms = self._neo4j_service.execute_read(
            query,
            {
                "node_id": node_id,
                **relationship_filters,
                "labels": labels,
                "fetch_limit": self._fetch_limit(limit),
            },
        )
        if not records:
            return None
        return self._build_response(records, elapsed_ms, limit, node_id)

    def expand(
        self,
        node_id: str,
        limit: int,
        labels: Optional[list[str]] = None,
        relationship_types: Optional[list[str]] = None,
        direction: Optional[Literal["incoming", "outgoing"]] = None,
    ) -> Optional[GraphResponse]:
        """Return a selected node and its bounded one-hop incoming/outgoing neighbours."""
        query = (
            "MATCH (n) WHERE n.id = $node_id "
            "OPTIONAL MATCH (n)-[r]-(m) "
            "WHERE r IS NULL OR ("
            "($relationship_types IS NULL OR type(r) IN $relationship_types) "
            "AND ($direction IS NULL OR "
            "($direction = 'outgoing' AND startNode(r) = n) OR "
            "($direction = 'incoming' AND endNode(r) = n)) "
            "AND ($labels IS NULL OR any(lbl IN labels(m) WHERE lbl IN $labels))"
            ") "
            "RETURN n, r, m "
            "ORDER BY m.id, type(r), startNode(r).id "
            "LIMIT $fetch_limit"
        )
        records, elapsed_ms = self._neo4j_service.execute_read(
            query,
            {
                "node_id": node_id,
                "labels": labels,
                "relationship_types": relationship_types,
                "direction": direction,
                "fetch_limit": self._fetch_limit(limit),
            },
        )
        if not records:
            return None
        return self._build_response(records, elapsed_ms, limit, node_id)

    def search(
        self,
        query_text: str,
        limit: int,
        labels: Optional[list[str]] = None,
    ) -> GraphResponse:
        """Case-insensitively search node property values using parameterized Cypher."""
        cypher = (
            "MATCH (n) "
            "WHERE ($labels IS NULL OR any(lbl IN labels(n) WHERE lbl IN $labels)) "
            "AND any(key IN keys(n) "
            "WHERE toLower(toString(n[key])) CONTAINS toLower($query)) "
            "RETURN n "
            "ORDER BY n.id "
            "LIMIT $fetch_limit"
        )
        records, elapsed_ms = self._neo4j_service.execute_read(
            cypher,
            {"query": query_text, "labels": labels, "fetch_limit": self._fetch_limit(limit)},
        )
        return self._build_response(records, elapsed_ms, limit)
