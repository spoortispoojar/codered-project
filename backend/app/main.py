"""FastAPI application entrypoint for Module 1."""

from contextlib import asynccontextmanager
import logging
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings
from app.routers.ai import router as ai_router
from app.routers.connection import router as connection_router
from app.routers.graph import router as graph_router
from app.services.ai_service import AIService
from app.services.neo4j_service import Neo4jService

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    neo4j_service: Neo4jService | None = None,
    ai_service: AIService | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application instance."""
    resolved_settings = settings or Settings()
    service = neo4j_service or Neo4jService(resolved_settings)
    owns_startup_connect = neo4j_service is None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.neo4j_service = service
        if owns_startup_connect:
            service.connect_from_settings()
        try:
            yield
        finally:
            service.close()

    app = FastAPI(
        title="Intelligent Knowledge Graph Visualization API",
        version="0.1.0",
        description="Neo4j connection management, schema introspection, and bounded graph navigation.",
        lifespan=lifespan,
    )

    app.state.settings = resolved_settings
    app.state.neo4j_service = service
    app.state.ai_service = ai_service or AIService(resolved_settings, service)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error while serving %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal server error occurred."},
        )

    app.include_router(connection_router, prefix="/api/v1")
    app.include_router(graph_router, prefix="/api/v1/graph")
    app.include_router(ai_router, prefix="/api/v1")
    return app


app = create_app()
