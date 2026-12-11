"""Bounded graph overview, drilldown, expansion, and search APIs."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.models.graph_models import GraphResponse, ImpactResponse
from app.services.graph_service import NODE_LABELS, RELATIONSHIP_TYPES, GraphService
from app.services.impact_service import ImpactService
from app.services.neo4j_service import (
    Neo4jAuthError,
    Neo4jDatabaseNotFoundError,
    Neo4jNotConnectedError,
    Neo4jQueryError,
    Neo4jUnavailableError,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["graph"])
DEFAULT_LIMIT = 50


def _parse_filter(value: Optional[str], allowed: frozenset[str], name: str) -> Optional[list[str]]:
    if value is None:
        return None
    values = [item.strip() for item in value.split(",")]
    if not values or any(not item for item in values):
        raise HTTPException(status_code=422, detail=f"{name} must be a comma-separated list.")
    invalid = sorted(set(values) - allowed)
    if invalid:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported {name}: {', '.join(invalid)}.",
        )
    return list(dict.fromkeys(values))


def _get_graph_service(request: Request) -> GraphService:
    return GraphService(request.app.state.neo4j_service)


def _resolve_limit(request: Request, limit: int) -> int:
    maximum = request.app.state.settings.max_query_limit
    if limit > maximum:
        raise HTTPException(
            status_code=422,
            detail=f"limit must not exceed the configured maximum of {maximum}.",
        )
    return limit


def _execute_graph_operation(operation):
    try:
        return operation()
    except Neo4jNotConnectedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No active Neo4j connection. Connect first.",
        ) from exc
    except Neo4jAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Neo4j authorization failed.",
        ) from exc
    except Neo4jDatabaseNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The configured Neo4j database is unavailable.",
        ) from exc
    except Neo4jUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Neo4j is temporarily unavailable.",
        ) from exc
    except Neo4jQueryError as exc:
        logger.warning("Graph read query failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The graph query could not be completed.",
        ) from exc


@router.get("/overview", response_model=GraphResponse)
def get_overview(
    request: Request,
    application_id: Optional[str] = Query(default=None, min_length=1),
    labels: Optional[str] = Query(default=None, description="Comma-separated node labels"),
    relationship_types: Optional[str] = Query(
        default=None, description="Comma-separated relationship types"
    ),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1),
) -> GraphResponse:
    """Return all applications and a bounded slice of their immediate connections."""
    parsed_labels = _parse_filter(labels, NODE_LABELS, "labels")
    parsed_relationship_types = _parse_filter(
        relationship_types, RELATIONSHIP_TYPES, "relationship_types"
    )
    resolved_limit = _resolve_limit(request, limit)
    return _execute_graph_operation(
        lambda: _get_graph_service(request).overview(
            resolved_limit, application_id, parsed_labels, parsed_relationship_types
        )
    )


@router.get("/drilldown/{node_id}", response_model=GraphResponse)
def drilldown_node(
    node_id: str,
    request: Request,
    labels: Optional[str] = Query(default=None, description="Comma-separated node labels"),
    relationship_types: Optional[str] = Query(
        default=None, description="Comma-separated relationship types"
    ),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1),
) -> GraphResponse:
    """Return immediate hierarchy and relevant connections for one known node."""
    parsed_labels = _parse_filter(labels, NODE_LABELS, "labels")
    parsed_relationship_types = _parse_filter(
        relationship_types, RELATIONSHIP_TYPES, "relationship_types"
    )
    resolved_limit = _resolve_limit(request, limit)
    result = _execute_graph_operation(
        lambda: _get_graph_service(request).drilldown(
            node_id, resolved_limit, parsed_labels, parsed_relationship_types
        )
    )
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph node not found.")
    return result


@router.get("/expand/{node_id}", response_model=GraphResponse)
def expand_node(
    node_id: str,
    request: Request,
    labels: Optional[str] = Query(default=None, description="Comma-separated neighbour labels"),
    relationship_types: Optional[str] = Query(
        default=None, description="Comma-separated relationship types"
    ),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1),
) -> GraphResponse:
    """Return one-hop incoming and outgoing edges for a selected graph node."""
    parsed_labels = _parse_filter(labels, NODE_LABELS, "labels")
    parsed_relationship_types = _parse_filter(
        relationship_types, RELATIONSHIP_TYPES, "relationship_types"
    )
    resolved_limit = _resolve_limit(request, limit)
    result = _execute_graph_operation(
        lambda: _get_graph_service(request).expand(
            node_id, resolved_limit, parsed_labels, parsed_relationship_types
        )
    )
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph node not found.")
    return result


@router.get("/search", response_model=GraphResponse)
def search_graph(
    request: Request,
    q: str = Query(min_length=1, description="Case-insensitive search text"),
    labels: Optional[str] = Query(default=None, description="Comma-separated node labels"),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1),
) -> GraphResponse:
    """Search all node properties case-insensitively, optionally filtering labels."""
    cleaned_query = q.strip()
    if not cleaned_query:
        raise HTTPException(status_code=422, detail="q must not be blank.")
    parsed_labels = _parse_filter(labels, NODE_LABELS, "labels")
    resolved_limit = _resolve_limit(request, limit)
    return _execute_graph_operation(
        lambda: _get_graph_service(request).search(cleaned_query, resolved_limit, parsed_labels)
    )


@router.get("/impact/{node_id}", response_model=ImpactResponse)
def analyze_impact(
    node_id: str,
    request: Request,
    depth: int = Query(
        default=2,
        ge=1,
        le=4,
        description="Maximum dependency path length (1-4 hops)",
    ),
) -> ImpactResponse:
    """Return bounded upstream dependents and downstream dependencies for a node."""
    service = ImpactService(
        request.app.state.neo4j_service,
        max_paths=request.app.state.settings.max_query_limit,
    )
    result = _execute_graph_operation(lambda: service.analyze(node_id, depth))
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph node not found.")
    return result
