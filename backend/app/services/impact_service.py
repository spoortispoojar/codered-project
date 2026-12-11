"""Bounded upstream/downstream analysis over directed dependency relationships.

Stored relationships point from the referencing/acting entity to the referenced
resource. Downstream follows those arrows; upstream walks them in reverse to find
entities that reference the selected target. CONTAINS is deliberately excluded:
ownership alone does not establish dependency propagation.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from app.models.graph_models import (
    GraphEdge,
    ImpactGroup,
    ImpactMeta,
    ImpactNode,
    ImpactResponse,
    ImpactSummary,
)
from app.services.neo4j_service import Neo4jService
from app.services.normalizer import normalize_node, normalize_records

MAX_IMPACT_DEPTH = 4
DEPENDENCY_RELATIONSHIP_PATTERN = (
    "CALLS|READS|WRITES|DEPENDS_ON|IMPLEMENTS|USES"
)


class ImpactService:
    """Computes bounded dependency paths using read-only Neo4j queries."""

    def __init__(self, neo4j_service: Neo4jService, max_paths: int = 100) -> None:
        if max_paths < 1:
            raise ValueError("max_paths must be at least 1.")
        self._neo4j_service = neo4j_service
        self._max_paths = max_paths

    def analyze(self, node_id: str, depth: int = 2) -> Optional[ImpactResponse]:
        """Return shortest-hop upstream/downstream dependencies, or None if absent."""
        if not 1 <= depth <= MAX_IMPACT_DEPTH:
            raise ValueError(f"depth must be between 1 and {MAX_IMPACT_DEPTH}.")

        relationship_pattern = DEPENDENCY_RELATIONSHIP_PATTERN
        cypher = (
            "MATCH (target) WHERE target.id = $node_id "
            "CALL (target) { "
            f"OPTIONAL MATCH upstream_path = (target)<-[:{relationship_pattern}*1..4]-(upstream_node) "
            "WHERE length(upstream_path) <= $depth "
            "AND all(path_node IN nodes(upstream_path) WHERE "
            "single(candidate IN nodes(upstream_path) WHERE candidate = path_node)) "
            "WITH upstream_path, length(upstream_path) AS hops "
            "ORDER BY hops "
            "LIMIT $path_limit "
            "RETURN collect(upstream_path) AS upstream_paths "
            "} "
            "CALL (target) { "
            f"OPTIONAL MATCH downstream_path = (target)-[:{relationship_pattern}*1..4]->(downstream_node) "
            "WHERE length(downstream_path) <= $depth "
            "AND all(path_node IN nodes(downstream_path) WHERE "
            "single(candidate IN nodes(downstream_path) WHERE candidate = path_node)) "
            "WITH downstream_path, length(downstream_path) AS hops "
            "ORDER BY hops "
            "LIMIT $path_limit "
            "RETURN collect(downstream_path) AS downstream_paths "
            "} "
            "RETURN target, upstream_paths, downstream_paths"
        )
        records, elapsed_ms = self._neo4j_service.execute_read(
            cypher,
            {
                "node_id": node_id,
                "depth": depth,
                "path_limit": self._max_paths + 1,
            },
        )
        if not records:
            return None

        record = records[0]
        target_node = record.get("target")
        target = normalize_node(target_node)
        upstream_paths = record.get("upstream_paths") or []
        downstream_paths = record.get("downstream_paths") or []

        upstream = self._build_group(
            upstream_paths, target.id, "upstream", self._max_paths
        )
        downstream = self._build_group(
            downstream_paths, target.id, "downstream", self._max_paths
        )
        affected_ids = {
            node.id for node in upstream.nodes
        } | {node.id for node in downstream.nodes}
        return ImpactResponse(
            target=target,
            upstream=upstream,
            downstream=downstream,
            summary=ImpactSummary(
                upstream_count=len(upstream.nodes),
                downstream_count=len(downstream.nodes),
                total_affected_nodes=len(affected_ids),
                max_depth=depth,
            ),
            meta=ImpactMeta(
                requested_depth=depth,
                truncated=(
                    len(upstream_paths) > self._max_paths
                    or len(downstream_paths) > self._max_paths
                ),
                result_limit=self._max_paths,
                elapsed_ms=elapsed_ms,
            ),
        )

    @staticmethod
    def _build_group(
        paths: list[Any],
        target_id: str,
        direction: Literal["upstream", "downstream"],
        max_paths: int,
    ) -> ImpactGroup:
        """Normalize paths, deduplicate results, and retain minimum node distance."""
        selected_paths = paths[:max_paths]
        nodes, edges = normalize_records(selected_paths)
        distances: dict[str, int] = {}
        for path in selected_paths:
            for hop_distance, node in enumerate(path.nodes):
                normalized = normalize_node(node)
                if normalized.id == target_id or hop_distance == 0:
                    continue
                previous = distances.get(normalized.id)
                if previous is None or hop_distance < previous:
                    distances[normalized.id] = hop_distance

        impact_nodes = [
            ImpactNode(
                **node.model_dump(),
                hop_distance=distances[node.id],
                impact_direction=direction,
            )
            for node in nodes
            if node.id in distances
        ]
        impact_nodes.sort(key=lambda node: (node.hop_distance, node.id))
        affected_ids = set(distances)
        impact_edges: list[GraphEdge] = [
            edge
            for edge in edges
            if edge.source == target_id
            or edge.target == target_id
            or (edge.source in affected_ids and edge.target in affected_ids)
        ]
        impact_edges.sort(key=lambda edge: edge.id)
        return ImpactGroup(nodes=impact_nodes, edges=impact_edges)
