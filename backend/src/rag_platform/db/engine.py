from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from rag_platform.core.config import Settings, WorkerSettings


def create_database_engine(settings: Settings) -> AsyncEngine | None:
    if settings.database_url is None:
        return None
    return create_async_engine(
        settings.database_url.get_secret_value(),
        echo=False,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
        connect_args={
            "connect_timeout": settings.database_connect_timeout_seconds,
            "prepare_threshold": None,
        },
    )


def create_worker_engine(settings: WorkerSettings) -> AsyncEngine:
    if settings.worker_database_url is None:
        raise ValueError("WORKER_DATABASE_URL is required.")
    return create_async_engine(
        settings.worker_database_url.get_secret_value(),
        echo=False,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=0,
        pool_timeout=10,
        connect_args={"connect_timeout": 10, "prepare_threshold": None},
    )
