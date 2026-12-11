"""Health, dynamic Neo4j connection, and schema introspection endpoints."""

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.models.graph_models import (
    ConnectionRequest,
    ConnectionStatusResponse,
    HealthResponse,
    SchemaSummary,
)
from app.services.neo4j_service import (
    Neo4jAuthError,
    Neo4jDatabaseNotFoundError,
    Neo4jNotConnectedError,
    Neo4jQueryError,
    Neo4jService,
    Neo4jUnavailableError,
)

router = APIRouter(tags=["connection"])


def _get_neo4j_service(request: Request) -> Neo4jService:
    """Retrieve the shared Neo4jService instance from application state."""
    return request.app.state.neo4j_service


@router.get("/health", response_model=HealthResponse)
def get_health(request: Request) -> HealthResponse:
    """Return service liveness and current Neo4j connection status."""
    service = _get_neo4j_service(request)
    return HealthResponse(
        status="ok",
        neo4j_connected=service.is_connected,
        database=service.database,
        dedicated_readonly_credentials=service.dedicated_readonly_credentials,
        schema_cached=service.has_cached_schema,
    )


@router.post("/connection/connect", response_model=ConnectionStatusResponse)
def connect_neo4j(payload: ConnectionRequest, request: Request) -> ConnectionStatusResponse:
    """Connect dynamically to a Neo4j instance and return introspected schema metadata."""
    service = _get_neo4j_service(request)
    username, password, is_dedicated_ro = payload.resolve_effective_auth()

    try:
        schema = service.connect(
            uri=payload.uri,
            username=username,
            password=password,
            database=payload.database,
            dedicated_readonly=is_dedicated_ro,
        )
    except Neo4jAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except Neo4jDatabaseNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Neo4jUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except Neo4jQueryError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return ConnectionStatusResponse(
        connected=True,
        database=service.database,
        empty_database=schema.is_empty,
        read_only_mode=True,
        dedicated_readonly_credentials=is_dedicated_ro,
        schema_summary=schema,
        elapsed_ms=schema.elapsed_ms,
    )


@router.get("/connection/schema", response_model=SchemaSummary)
def get_schema(
    request: Request,
    refresh: bool = Query(default=False, description="Bypass cache and re-introspect schema"),
) -> SchemaSummary:
    """Return cached or freshly introspected Neo4j schema metadata."""
    service = _get_neo4j_service(request)
    try:
        return service.introspect_schema(refresh=refresh)
    except Neo4jNotConnectedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except Neo4jAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except Neo4jDatabaseNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Neo4jUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except Neo4jQueryError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
