"""API tests for bounded Module 3 graph navigation."""

from __future__ import annotations

from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.graph_service import GraphService
from app.services.neo4j_service import Neo4jService


class FakeNode:
    def __init__(self, label: str, properties: dict[str, Any]) -> None:
        self.labels = frozenset({label})
        self._properties = properties
        self.element_id = f"node-{properties['id']}"

    def items(self):
        return self._properties.items()

    def __getitem__(self, key: str) -> Any:
        return self._properties[key]


class FakeRelationship:
    def __init__(
        self,
        rel_type: str,
        start_node: FakeNode,
        end_node: FakeNode,
        properties: Optional[dict[str, Any]] = None,
    ) -> None:
        self.type = rel_type
        self.start_node = start_node
        self.end_node = end_node
        self._properties = properties or {}
        self.element_id = f"{start_node.element_id}-{rel_type}-{end_node.element_id}"

    def items(self):
        return self._properties.items()


class FakeRecord(dict):
    def values(self):
        return super().values()


APP = FakeNode(
    "Application",
    {"id": "app:billing-engine", "name": "Billing & Fee Engine", "description": "Billing"},
)
BILL = FakeNode(
    "Program",
    {"id": "prog:BILLCALC", "name": "BILLCALC", "language": "COBOL"},
)
FEEPOST = FakeNode("Program", {"id": "prog:FEEPOST", "name": "FEEPOST"})
FUNCTION = FakeNode(
    "Function",
    {"id": "fn:BILLCALC:CALC-LATE-FEE", "name": "CALC-LATE-FEE"},
)
VARIABLE = FakeNode("Variable", {"id": "var:WS-LATE-FEE-AMT", "name": "WS-LATE-FEE-AMT"})
TABLE = FakeNode("DatabaseTable", {"id": "tbl:INVOICE_HEADER", "name": "INVOICE_HEADER"})
FIELD = FakeNode("Field", {"id": "fld:INVOICE_HEADER.LATE_FEE_AMT", "name": "LATE_FEE_AMT"})
RULE = FakeNode("BusinessRule", {"id": "rule:BR-104", "rule_code": "BR-104"})

CONTAINS_PROGRAM = FakeRelationship("CONTAINS", APP, BILL)
CONTAINS_FUNCTION = FakeRelationship("CONTAINS", BILL, FUNCTION)
CONTAINS_FIELD = FakeRelationship("CONTAINS", TABLE, FIELD)
CALLS_IN = FakeRelationship("CALLS", FEEPOST, BILL)
READS = FakeRelationship("READS", BILL, TABLE)
USES = FakeRelationship("USES", FUNCTION, VARIABLE)
IMPLEMENTS = FakeRelationship("IMPLEMENTS", FUNCTION, RULE)
ALL_NODES = [APP, BILL, FEEPOST, FUNCTION, VARIABLE, TABLE, FIELD, RULE]
ALL_RELATIONSHIPS = [
    CONTAINS_PROGRAM,
    CONTAINS_FUNCTION,
    CONTAINS_FIELD,
    CALLS_IN,
    READS,
    READS,
    USES,
    IMPLEMENTS,
]


def _record(**values: Any) -> FakeRecord:
    return FakeRecord(values)


def _fake_read(captured: list[tuple[str, dict[str, Any]]]):
    def execute_read(cypher: str, params: Optional[dict[str, Any]] = None, **_kwargs: Any):
        params = params or {}
        captured.append((cypher, params))
        if "MATCH (a:Application)" in cypher:
            applications = [APP] if params["application_id"] in (None, APP["id"]) else []
            rows = []
            for app in applications:
                for rel in (CONTAINS_PROGRAM,):
                    if params["relationship_types"] is None or rel.type in params["relationship_types"]:
                        if params["labels"] is None or "Program" in params["labels"]:
                            rows.append(_record(a=app, r=rel, n=rel.end_node))
                rows.append(_record(a=app, r=None, n=None))
            return rows[: params["fetch_limit"]], 1.0

        if "any(key IN keys(n)" in cypher:
            found = []
            text = params["query"].casefold()
            for node in ALL_NODES:
                if params["labels"] is not None and not set(node.labels).intersection(params["labels"]):
                    continue
                if any(text in str(value).casefold() for value in node._properties.values()):
                    found.append(_record(n=node))
            return found[: params["fetch_limit"]], 0.7

        if "OPTIONAL MATCH (n)-[r]-(m)" in cypher:
            root = next((node for node in ALL_NODES if node["id"] == params["node_id"]), None)
            if root is None:
                return [], 0.2
            relevant = []
            for rel in ALL_RELATIONSHIPS:
                if rel.start_node is not root and rel.end_node is not root:
                    continue
                if params.get("direction") == "incoming" and rel.end_node is not root:
                    continue
                if params.get("direction") == "outgoing" and rel.start_node is not root:
                    continue
                root_label = next(iter(root.labels)).lower()
                if f"{root_label}_outgoing" in params:
                    allowed = (
                        rel.type in params[f"{root_label}_outgoing"] and rel.start_node is root
                    ) or (
                        rel.type in params[f"{root_label}_incoming"] and rel.end_node is root
                    )
                    if not allowed:
                        continue
                if params.get("relationship_types") is not None and rel.type not in params["relationship_types"]:
                    continue
                neighbour = rel.end_node if rel.start_node is root else rel.start_node
                if params.get("labels") is not None and not set(neighbour.labels).intersection(params["labels"]):
                    continue
                relevant.append(_record(n=root, r=rel, m=neighbour))
            if not relevant:
                relevant = [_record(n=root, r=None, m=None)]
            return relevant[: params["fetch_limit"]], 1.1

        raise AssertionError(f"Unexpected query: {cypher}")

    return execute_read


@pytest.fixture
def client() -> TestClient:
    settings = Settings(_env_file=None, MAX_QUERY_LIMIT=100)
    service = Neo4jService(settings)
    captured: list[tuple[str, dict[str, Any]]] = []
    service.execute_read = _fake_read(captured)  # type: ignore[method-assign]
    app = create_app(settings=settings, neo4j_service=service)
    app.state.graph_queries = captured
    with TestClient(app) as test_client:
        yield test_client


def test_overview_returns_application_hierarchy_and_stable_levels(client: TestClient) -> None:
    response = client.get("/api/v1/graph/overview")
    assert response.status_code == 200
    body = response.json()
    assert {node["id"] for node in body["nodes"]} == {APP["id"], BILL["id"]}
    assert body["edges"][0]["source"] == APP["id"]
    assert body["edges"][0]["target"] == BILL["id"]
    assert next(node for node in body["nodes"] if node["id"] == BILL["id"])["level"] == "program"
    assert body["meta"]["total_nodes"] == 2
    assert body["meta"]["total_edges"] == 1


def test_overview_applies_application_and_result_limit(client: TestClient) -> None:
    response = client.get(
        "/api/v1/graph/overview",
        params={"application_id": APP["id"], "limit": 1},
    )
    assert response.status_code == 200
    assert response.json()["meta"]["limit"] == 1
    assert response.json()["meta"]["truncated"] is True
    assert response.json()["meta"]["has_more"] is True


@pytest.mark.parametrize(
    ("node_id", "expected_neighbor"),
    [(APP["id"], BILL["id"]), (BILL["id"], FUNCTION["id"]), (FUNCTION["id"], VARIABLE["id"])],
)
def test_drilldown_respects_seeded_topology(
    client: TestClient, node_id: str, expected_neighbor: str
) -> None:
    response = client.get(f"/api/v1/graph/drilldown/{node_id}")
    assert response.status_code == 200
    body = response.json()
    assert node_id in {node["id"] for node in body["nodes"]}
    assert expected_neighbor in {node["id"] for node in body["nodes"]}


def test_drilldown_unknown_node_returns_404_and_leaf_is_empty(client: TestClient) -> None:
    assert client.get("/api/v1/graph/drilldown/missing").status_code == 404
    leaf = client.get("/api/v1/graph/drilldown/var:WS-LATE-FEE-AMT")
    assert leaf.status_code == 200
    assert [node["id"] for node in leaf.json()["nodes"]] == [VARIABLE["id"]]
    assert leaf.json()["edges"] == []


def test_expand_preserves_incoming_direction_and_deduplicates(client: TestClient) -> None:
    response = client.get(f"/api/v1/graph/expand/{BILL['id']}")
    assert response.status_code == 200
    body = response.json()
    assert len({node["id"] for node in body["nodes"]}) == len(body["nodes"])
    assert len({edge["id"] for edge in body["edges"]}) == len(body["edges"])
    assert {edge["direction"] for edge in body["edges"]} == {"incoming", "outgoing"}
    incoming = next(edge for edge in body["edges"] if edge["type"] == "CALLS")
    assert incoming["source"] == FEEPOST["id"]
    assert incoming["target"] == BILL["id"]
    assert incoming["direction"] == "incoming"


def test_expand_filters_relationship_and_neighbor_labels(client: TestClient) -> None:
    response = client.get(
        f"/api/v1/graph/expand/{BILL['id']}",
        params={"relationship_types": "READS", "labels": "DatabaseTable"},
    )
    body = response.json()
    assert response.status_code == 200
    assert {edge["type"] for edge in body["edges"]} == {"READS"}
    assert {node["id"] for node in body["nodes"]} == {BILL["id"], TABLE["id"]}


def test_internal_expand_direction_filter_is_parameterized(client: TestClient) -> None:
    service = GraphService(client.app.state.neo4j_service)

    result = service.expand(BILL["id"], limit=20, direction="incoming")

    assert result is not None
    assert result.edges
    assert all(edge.target == BILL["id"] for edge in result.edges)
    cypher, params = client.app.state.graph_queries[-1]
    assert "$direction IS NULL" in cypher
    assert params["direction"] == "incoming"


def test_search_known_program_is_case_insensitive_and_returns_empty_for_miss(
    client: TestClient,
) -> None:
    for query in ("BILLCALC", "billcalc"):
        response = client.get("/api/v1/graph/search", params={"q": query})
        assert response.status_code == 200
        assert BILL["id"] in {node["id"] for node in response.json()["nodes"]}
    no_match = client.get("/api/v1/graph/search", params={"q": "not-a-real-entity"})
    assert no_match.status_code == 200
    assert no_match.json()["nodes"] == []


def test_label_filter_and_invalid_filters_are_safe(client: TestClient) -> None:
    filtered = client.get("/api/v1/graph/search", params={"q": "billing", "labels": "Program"})
    assert filtered.status_code == 200
    assert all("Program" in node["labels"] for node in filtered.json()["nodes"])
    assert client.get(
        "/api/v1/graph/search", params={"q": "billing", "labels": "Program) MATCH (n)"}
    ).status_code == 422
    assert client.get(
        f"/api/v1/graph/expand/{BILL['id']}", params={"relationship_types": "CALLS|DELETE"}
    ).status_code == 422


def test_all_navigation_queries_are_read_only_and_limit_is_capped(client: TestClient) -> None:
    requests = [
        ("GET", "/api/v1/graph/overview"),
        ("GET", f"/api/v1/graph/drilldown/{BILL['id']}"),
        ("GET", f"/api/v1/graph/expand/{BILL['id']}"),
        ("GET", "/api/v1/graph/search?q=BILLCALC"),
    ]
    for method, path in requests:
        assert client.request(method, path).status_code == 200

    for cypher, _params in client.app.state.graph_queries:
        assert not any(
            word in cypher.upper().split()
            for word in ("CREATE", "MERGE", "DELETE", "DETACH", "SET", "REMOVE", "DROP")
        )
    assert client.get("/api/v1/graph/overview?limit=101").status_code == 422
    assert client.get("/api/v1/graph?cypher=CREATE%20(n)").status_code in (404, 405)
