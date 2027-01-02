import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

from rag_platform.api.auth import create_auth_router
from rag_platform.api.documents import DeletePayload, create_document_router
from rag_platform.api.routes import create_api_router
from rag_platform.core.config import Settings
from rag_platform.core.database_logging import log_database_failure
from rag_platform.core.errors import ApiError
from rag_platform.core.limiting import RateLimitMiddleware, SlidingWindowLimiter
from rag_platform.core.request_context import (
    RequestContextMiddleware,
    configure_logging,
    request_id_var,
)
from rag_platform.db.engine import create_database_engine
from rag_platform.ingestion.contracts import IngestPayload
from rag_platform.jobs.registry import JobDefinition, JobRegistry
from rag_platform.storage import create_blob_store

logger = logging.getLogger("rag_platform.database")


def _running_loop_class_name() -> str:
    return asyncio.get_running_loop().__class__.__name__


def _error(
    code: str,
    message: str,
    status_code: int,
    *,
    details: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": request_id_var.get(),
    }
    if details is not None:
        error["details"] = details
    return JSONResponse({"error": error}, status_code=status_code)


def _validation_details(exc: RequestValidationError) -> list[dict[str, Any]]:
    reason_by_type = {
        "missing": "Field is required.",
        "string_type": "Expected a string.",
        "int_type": "Expected an integer.",
        "bool_type": "Expected a boolean.",
        "greater_than": "Value is below the permitted minimum.",
        "greater_than_equal": "Value is below the permitted minimum.",
        "less_than": "Value exceeds the permitted maximum.",
        "less_than_equal": "Value exceeds the permitted maximum.",
        "literal_error": "Value is not one of the permitted options.",
    }
    return [
        {
            "location": list(error["loc"]),
            "reason": reason_by_type.get(str(error["type"]), "Invalid value."),
        }
        for error in exc.errors()
    ]


def create_app(
    settings: Settings,
    *,
    provider_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    configure_logging(settings.log_level)
    engine = create_database_engine(settings)
    blob_store = create_blob_store(settings)
    retrieval_service = None
    if engine is not None:
        from rag_platform.retrieval.service import RetrievalService

        retrieval_service = RetrievalService(engine, settings)
    job_registry = JobRegistry()
    job_registry.register("document.delete", JobDefinition(DeletePayload, timeout_seconds=120))
    job_registry.register(
        "document.ingest",
        JobDefinition(IngestPayload, timeout_seconds=420, max_attempts=3),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        warm_task: asyncio.Task[None] | None = None
        if engine is not None and _running_loop_class_name() == "ProactorEventLoop":
            logger.error(
                "Unsupported ProactorEventLoop; start uvicorn with "
                "--loop asyncio:SelectorEventLoop."
            )
        if retrieval_service is not None and settings.environment == "production":
            warm_task = asyncio.create_task(retrieval_service.warm_models())
        try:
            yield
        finally:
            if warm_task is not None and not warm_task.done():
                warm_task.cancel()
        if engine is not None:
            await engine.dispose()

    # The frontend and API use the same origin, so CORS middleware is unnecessary.
    app = FastAPI(
        title="RAG Document Intelligence Platform",
        version=settings.app_version,
        docs_url="/api/docs" if settings.api_docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.api_docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.blob_store = blob_store
    app.state.job_registry = job_registry
    app.state.retrieval_service = retrieval_service
    limiter = SlidingWindowLimiter()
    app.state.limiter = limiter
    app.add_middleware(
        RateLimitMiddleware,
        limiter=limiter,
        limit=settings.api_rate_limit_per_minute,
        trusted_networks=settings.trusted_proxy_networks,
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(create_api_router(settings, engine))
    app.include_router(create_document_router(settings, engine, blob_store, job_registry))
    app.include_router(create_auth_router(settings, engine, limiter, provider_transport))

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        del request
        response = _error(exc.code, exc.message, exc.status_code)
        for name, value in exc.headers.items():
            response.headers[name] = value
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        del request
        if exc.status_code == 404:
            return _error("not_found", "The requested resource was not found.", 404)
        if exc.status_code == 405:
            return _error("method_not_allowed", "The method is not allowed.", 405)
        return _error("internal_error", "An internal error occurred.", exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        del request
        return _error(
            "validation_error",
            "The request contains invalid fields.",
            422,
            details=_validation_details(exc),
        )

    @app.exception_handler(DBAPIError)
    @app.exception_handler(SQLAlchemyTimeoutError)
    async def database_unavailable_handler(
        request: Request,
        exc: Exception,
    ) -> Response:
        log_database_failure(exc)
        if request.url.path in {
            "/api/auth/google/callback",
            "/api/auth/github/callback",
        }:
            return RedirectResponse(
                "/?auth_error=service_unavailable",
                status_code=303,
                headers={"Cache-Control": "no-store"},
            )
        return _error("service_unavailable", "The service is temporarily unavailable.", 503)

    return app


def create_default_app() -> FastAPI:
    return create_app(Settings())
