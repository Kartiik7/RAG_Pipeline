from fastapi import APIRouter

from rag_platform.core.config import Settings


def create_api_router(settings: Settings) -> APIRouter:
    api_router = APIRouter(prefix="/api")

    @api_router.get("/livez")
    async def livez() -> dict[str, str]:
        return {"status": "ok", "version": settings.app_version}

    return api_router
