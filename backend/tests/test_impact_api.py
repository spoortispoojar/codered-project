"""HTTP contract tests for the impact analysis endpoint."""

from __future__ import annotations

from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.neo4j_service import Neo4jService


class FakeNode:
    labels = frozenset({"Program"})
    element_id = "element-prog:BILLCALC"

    def items(self):
        return {"id": "prog:BILLCALC", "name": "BILLCALC"}.items()


class FakeRecord(dict):
    pass


@pytest.fixture
def impact_client() -> tuple[TestClient, list[dict[str, Any]]]:
    settings = Settings(_env_file=None, MAX_QUERY_LIMIT=25)
    service = Neo4jService(settings)
    captured: list[dict[str, Any]] = []

    def execute_read(
        cypher: str, params: Optional[dict[str, Any]] = None, **_kwargs: Any
    ) -> tuple[list[FakeRecord], float]:
        query_params = params or {}
        captured.append({"cypher": cypher, "params": query_params})
        if query_params["node_id"] == "missing":
            return [], 0.1
        return [
            FakeRecord(
                target=FakeNode(),
                upstream_paths=[],
                downstream_paths=[],
            )
        ], 0.2

    service.execute_read = execute_read  # type: ignore[method-assign]
    app = create_app(settings=settings, neo4j_service=service)
    with TestClient(app) as client:
        yield client, captured


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_impact_endpoint_accepts_supported_depths_and_returns_target(
    impact_client: tuple[TestClient, list[dict[str, Any]]], depth: int
) -> None:
    client, captured = impact_client
    response = client.get(f"/api/v1/graph/impact/prog:BILLCALC?depth={depth}")
    assert response.status_code == 200
    body = response.json()
    assert body["target"]["id"] == "prog:BILLCALC"
    assert body["upstream"]["nodes"] == []
    assert body["downstream"]["nodes"] == []
    assert body["summary"] == {
        "upstream_count": 0,
        "downstream_count": 0,
        "total_affected_nodes": 0,
        "max_depth": depth,
    }
    assert captured[-1]["params"]["depth"] == depth


@pytest.mark.parametrize("depth", [0, 5])
def test_impact_endpoint_rejects_invalid_depth(
    impact_client: tuple[TestClient, list[dict[str, Any]]], depth: int
) -> None:
    client, _captured = impact_client
    assert client.get(f"/api/v1/graph/impact/prog:BILLCALC?depth={depth}").status_code == 422


def test_impact_endpoint_returns_404_for_missing_target(
    impact_client: tuple[TestClient, list[dict[str, Any]]]
) -> None:
    client, _captured = impact_client
    response = client.get("/api/v1/graph/impact/missing")
    assert response.status_code == 404
    assert response.json()["detail"] == "Graph node not found."
