from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

from rag_platform.api.routes import create_api_router
from rag_platform.core.config import Settings
from rag_platform.core.request_context import (
    RequestContextMiddleware,
    configure_logging,
    request_id_var,
)
from rag_platform.db.engine import create_database_engine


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


def create_app(settings: Settings) -> FastAPI:
    configure_logging(settings.log_level)
    engine = create_database_engine(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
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
    app.add_middleware(RequestContextMiddleware)
    app.include_router(create_api_router(settings, engine))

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
    ) -> JSONResponse:
        del request, exc
        return _error("service_unavailable", "The service is temporarily unavailable.", 503)

    return app


def create_default_app() -> FastAPI:
    return create_app(Settings())
