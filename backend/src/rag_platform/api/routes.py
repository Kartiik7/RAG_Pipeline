from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.core.config import Settings
from rag_platform.core.database_logging import log_database_failure
from rag_platform.db.transactions import system_transaction


def create_api_router(settings: Settings, engine: AsyncEngine | None) -> APIRouter:
    api_router = APIRouter(prefix="/api")

    @api_router.get("/livez")
    async def livez() -> dict[str, str]:
        return {"status": "ok", "version": settings.app_version}

    @api_router.get("/readyz")
    async def readyz() -> JSONResponse:
        if engine is None:
            return JSONResponse(
                {"status": "unavailable", "checks": {"postgres": "down"}},
                status_code=503,
            )
        try:
            async with system_transaction(engine) as connection:
                await connection.execute("SELECT set_config('statement_timeout', '1500ms', true)")
                await connection.execute("SELECT 1")
        except (DBAPIError, SQLAlchemyTimeoutError) as exc:
            log_database_failure(exc)
            return JSONResponse(
                {"status": "unavailable", "checks": {"postgres": "down"}},
                status_code=503,
            )
        return JSONResponse({"status": "ok", "checks": {"postgres": "ok"}})

    return api_router
