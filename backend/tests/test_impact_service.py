"""Unit tests for directed, bounded impact-path analysis."""

from __future__ import annotations

from typing import Any, Optional

import pytest

from app.services.impact_service import ImpactService


class FakeNode:
    def __init__(self, label: str, node_id: str, name: str) -> None:
        self.labels = frozenset({label})
        self._properties = {"id": node_id, "name": name}
        self.element_id = f"element-{node_id}"

    def items(self):
        return self._properties.items()


class FakeRelationship:
    def __init__(self, rel_type: str, source: FakeNode, target: FakeNode) -> None:
        self.type = rel_type
        self.start_node = source
        self.end_node = target
        self._properties = {"id": f"{source._properties['id']}--{rel_type}--{target._properties['id']}"}
        self.element_id = self._properties["id"]

    def items(self):
        return self._properties.items()


class FakePath:
    def __init__(self, nodes: list[FakeNode], relationships: list[FakeRelationship]) -> None:
        self.nodes = tuple(nodes)
        self.relationships = tuple(relationships)


class FakeNeo4jService:
    def __init__(self, nodes: list[FakeNode], relationships: list[FakeRelationship]) -> None:
        self.nodes = nodes
        self.relationships = relationships
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute_read(
        self, cypher: str, params: Optional[dict[str, Any]] = None, **_kwargs: Any
    ) -> tuple[list[dict[str, Any]], float]:
        params = params or {}
        self.calls.append((cypher, params))
        target = next(
            (node for node in self.nodes if node._properties["id"] == params["node_id"]),
            None,
        )
        if target is None:
            return [], 1.0
        depth = params["depth"]
        return [
            {
                "target": target,
                "upstream_paths": self._paths(target, "upstream", depth, params["path_limit"]),
                "downstream_paths": self._paths(
                    target, "downstream", depth, params["path_limit"]
                ),
            }
        ], 1.0

    def _paths(
        self, target: FakeNode, direction: str, depth: int, path_limit: int
    ) -> list[FakePath]:
        found: list[FakePath] = []

        def walk(
            current: FakeNode,
            path_nodes: list[FakeNode],
            path_relationships: list[FakeRelationship],
        ) -> None:
            if len(path_relationships) == depth:
                return
            for relationship in self.relationships:
                if direction == "upstream" and relationship.end_node is current:
                    neighbour = relationship.start_node
                elif direction == "downstream" and relationship.start_node is current:
                    neighbour = relationship.end_node
                else:
                    continue
                if relationship.type == "CONTAINS" or neighbour in path_nodes:
                    continue
                next_nodes = [*path_nodes, neighbour]
                next_relationships = [*path_relationships, relationship]
                found.append(FakePath(next_nodes, next_relationships))
                walk(neighbour, next_nodes, next_relationships)

        walk(target, [target], [])
        found.sort(key=lambda path: len(path.relationships))
        return found[:path_limit]


@pytest.fixture
def impact_graph() -> tuple[FakeNeo4jService, dict[str, FakeNode]]:
    nodes = {
        "bill": FakeNode("Program", "prog:BILLCALC", "BILLCALC"),
        "feepost": FakeNode("Program", "prog:FEEPOST", "FEEPOST"),
        "stmtgen": FakeNode("Program", "prog:STMTGEN", "STMTGEN"),
        "custmnt": FakeNode("Program", "prog:CUSTMNT", "CUSTMNT"),
        "acctval": FakeNode("Program", "prog:ACCTVAL", "ACCTVAL"),
        "paypost": FakeNode("Program", "prog:PAYPOST", "PAYPOST"),
        "reconbat": FakeNode("Program", "prog:RECONBAT", "RECONBAT"),
        "table": FakeNode("DatabaseTable", "tbl:INVOICE_HEADER", "INVOICE_HEADER"),
        "app": FakeNode("Application", "app:billing-engine", "Billing"),
        "function": FakeNode("Function", "fn:BILLCALC:CALC-LATE-FEE", "CALC-LATE-FEE"),
        "caller": FakeNode("Function", "fn:FEEPOST:POST-FEE-LEDGER", "POST-FEE-LEDGER"),
        "field": FakeNode("Field", "fld:INVOICE_HEADER.LATE_FEE_AMT", "LATE_FEE_AMT"),
        "rule": FakeNode("BusinessRule", "rule:BR-104", "BR-104"),
        "orphan": FakeNode("Program", "prog:ORPHAN", "ORPHAN"),
    }
    relationships = [
        FakeRelationship("CALLS", nodes["feepost"], nodes["bill"]),
        FakeRelationship("CALLS", nodes["stmtgen"], nodes["bill"]),
        FakeRelationship("CALLS", nodes["stmtgen"], nodes["feepost"]),
        FakeRelationship("CALLS", nodes["bill"], nodes["custmnt"]),
        FakeRelationship("CALLS", nodes["custmnt"], nodes["acctval"]),
        FakeRelationship("CALLS", nodes["acctval"], nodes["paypost"]),
        FakeRelationship("CALLS", nodes["paypost"], nodes["reconbat"]),
        FakeRelationship("READS", nodes["bill"], nodes["table"]),
        FakeRelationship("CONTAINS", nodes["app"], nodes["bill"]),
        FakeRelationship("CALLS", nodes["caller"], nodes["function"]),
        FakeRelationship("READS", nodes["function"], nodes["field"]),
        FakeRelationship("IMPLEMENTS", nodes["function"], nodes["rule"]),
    ]
    return FakeNeo4jService(list(nodes.values()), relationships), nodes


def test_program_impact_classifies_directions_and_preserves_edge_orientation(
    impact_graph: tuple[FakeNeo4jService, dict[str, FakeNode]],
) -> None:
    service, nodes = impact_graph
    result = ImpactService(service).analyze("prog:BILLCALC", depth=2)
    assert result is not None
    upstream = {node.id: node for node in result.upstream.nodes}
    downstream = {node.id: node for node in result.downstream.nodes}

    assert upstream["prog:FEEPOST"].impact_direction == "upstream"
    assert upstream["prog:STMTGEN"].hop_distance == 1
    assert downstream["prog:CUSTMNT"].impact_direction == "downstream"
    assert downstream["prog:ACCTVAL"].hop_distance == 2
    assert downstream["tbl:INVOICE_HEADER"].hop_distance == 1
    assert result.target.id not in upstream
    assert result.target.id not in downstream
    assert "app:billing-engine" not in upstream
    assert "app:billing-engine" not in downstream

    incoming_call = next(edge for edge in result.upstream.edges if edge.type == "CALLS")
    outgoing_call = next(edge for edge in result.downstream.edges if edge.type == "CALLS")
    assert (incoming_call.source, incoming_call.target) == (
        nodes["feepost"]._properties["id"],
        result.target.id,
    )
    assert (outgoing_call.source, outgoing_call.target) == (
        result.target.id,
        nodes["custmnt"]._properties["id"],
    )


def test_function_impact_includes_rule_and_field_dependencies(
    impact_graph: tuple[FakeNeo4jService, dict[str, FakeNode]],
) -> None:
    service, _nodes = impact_graph
    result = ImpactService(service).analyze("fn:BILLCALC:CALC-LATE-FEE", depth=1)
    assert result is not None
    assert [node.id for node in result.upstream.nodes] == ["fn:FEEPOST:POST-FEE-LEDGER"]
    assert {node.id for node in result.downstream.nodes} == {
        "fld:INVOICE_HEADER.LATE_FEE_AMT",
        "rule:BR-104",
    }
    assert {edge.type for edge in result.downstream.edges} == {"READS", "IMPLEMENTS"}


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_requested_depth_limits_paths_and_is_passed_as_a_parameter(
    impact_graph: tuple[FakeNeo4jService, dict[str, FakeNode]], depth: int
) -> None:
    service, _nodes = impact_graph
    result = ImpactService(service).analyze("prog:BILLCALC", depth=depth)
    assert result is not None
    assert result.meta.requested_depth == depth
    assert result.summary.max_depth == depth
    assert all(node.hop_distance <= depth for node in result.downstream.nodes)
    assert service.calls[0][1]["depth"] == depth
    assert "CONTAINS" not in service.calls[0][0]


def test_shortest_distance_deduplication_summary_and_bounded_read(
    impact_graph: tuple[FakeNeo4jService, dict[str, FakeNode]],
) -> None:
    service, _nodes = impact_graph
    result = ImpactService(service, max_paths=100).analyze("prog:BILLCALC", depth=4)
    assert result is not None
    assert sum(node.id == "prog:STMTGEN" for node in result.upstream.nodes) == 1
    assert next(node for node in result.upstream.nodes if node.id == "prog:STMTGEN").hop_distance == 1
    assert len({edge.id for edge in result.upstream.edges}) == len(result.upstream.edges)
    assert len({edge.id for edge in result.downstream.edges}) == len(result.downstream.edges)
    assert result.summary.upstream_count == len(result.upstream.nodes)
    assert result.summary.downstream_count == len(result.downstream.nodes)
    assert result.summary.total_affected_nodes == len(
        {node.id for node in result.upstream.nodes + result.downstream.nodes}
    )
    assert len({node.id for node in result.upstream.nodes}) == len(result.upstream.nodes)
    assert len({node.id for node in result.downstream.nodes}) == len(result.downstream.nodes)
    cypher, params = service.calls[0]
    assert params["path_limit"] == 101
    assert "*1..4" in cypher
    assert not any(
        keyword in cypher.upper().split()
        for keyword in ("CREATE", "MERGE", "DELETE", "SET", "REMOVE", "DROP")
    )


def test_path_limit_reports_truncation(
    impact_graph: tuple[FakeNeo4jService, dict[str, FakeNode]],
) -> None:
    service, _nodes = impact_graph
    result = ImpactService(service, max_paths=1).analyze("prog:BILLCALC", depth=4)
    assert result is not None
    assert result.meta.truncated is True
    assert result.meta.result_limit == 1


def test_disconnected_node_returns_empty_groups_and_unknown_node_is_absent(
    impact_graph: tuple[FakeNeo4jService, dict[str, FakeNode]],
) -> None:
    service, nodes = impact_graph
    disconnected = ImpactService(service).analyze(nodes["orphan"]._properties["id"])
    assert disconnected is not None
    assert disconnected.upstream.nodes == []
    assert disconnected.downstream.nodes == []
    assert disconnected.upstream.edges == []
    assert disconnected.downstream.edges == []
    assert disconnected.summary.total_affected_nodes == 0
    assert ImpactService(service).analyze("missing") is None


@pytest.mark.parametrize("depth", [0, 5])
def test_service_rejects_depth_outside_supported_range(
    impact_graph: tuple[FakeNeo4jService, dict[str, FakeNode]], depth: int
) -> None:
    service, _nodes = impact_graph
    with pytest.raises(ValueError, match="between 1 and 4"):
        ImpactService(service).analyze("prog:BILLCALC", depth=depth)
