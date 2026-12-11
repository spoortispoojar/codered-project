"""Natural-language graph exploration API."""

import logging

from fastapi import APIRouter, HTTPException, Request, status

from app.models.ai_models import AIQueryRequest, AIQueryResponse
from app.services.ai_service import (
    AIAmbiguousNodeError,
    AIConfigurationError,
    AIIntentTargetRequiredError,
    AINodeNotFoundError,
    AIProviderError,
    AIProviderRateLimitError,
    AIProviderTimeoutError,
    AIProviderUnavailableError,
)
from app.services.neo4j_service import (
    Neo4jAuthError,
    Neo4jDatabaseNotFoundError,
    Neo4jNotConnectedError,
    Neo4jQueryError,
    Neo4jUnavailableError,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["ai"])


@router.post("/ai/query", response_model=AIQueryResponse)
def query_graph_with_ai(
    payload: AIQueryRequest,
    request: Request,
) -> AIQueryResponse:
    """Interpret a question, execute a bounded read operation, and explain its graph results."""
    try:
        return request.app.state.ai_service.query(
            payload.question,
            context_node_id=payload.context_node_id,
        )
    except AIConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except AIIntentTargetRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except AINodeNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except AIAmbiguousNodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except AIProviderTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        ) from exc
    except AIProviderRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
            headers={"Retry-After": "5"},
        ) from exc
    except AIProviderUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except AIProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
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
    except (Neo4jUnavailableError, Neo4jQueryError) as exc:
        logger.warning("AI graph read failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The graph data could not be retrieved. Check the Neo4j connection.",
        ) from exc
