import os
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.core.config import Settings
from rag_platform.db.engine import create_database_engine
from rag_platform.db.transactions import (
    system_transaction,
    tenant_transaction,
)

pytestmark = pytest.mark.neon


def _pooled_engine_url(role: str, password: str) -> str:
    template = os.environ["NEON_POOLED_URL"]
    url = make_url(template).set(
        drivername="postgresql+psycopg",
        username=role,
        password=password,
    )
    return url.render_as_string(hide_password=False)


@pytest_asyncio.fixture
async def app_engine() -> AsyncIterator[AsyncEngine]:
    template = os.environ.get("NEON_POOLED_URL")
    password = os.environ.get("RAG_APP_PASSWORD")
    if not template or not password:
        pytest.skip("Neon pooled credentials are not configured.")
    settings = Settings(
        environment="test",
        database_url=SecretStr(_pooled_engine_url("rag_app", password)),
        database_pool_size=1,
    )
    engine = create_database_engine(settings)
    assert engine is not None
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_neon_pooled_role_version_and_tenant_isolation(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as connection:
        version = (await connection.execute(text("SHOW server_version"))).scalar_one()
        role = (
            await connection.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            )
        ).one()
        print(
            f"Neon server_version={version}; role={role[0]} superuser={role[1]} bypassrls={role[2]}"
        )
        assert role == ("rag_app", False, False)

    tenant_id = uuid.uuid4()
    async with tenant_transaction(app_engine, tenant_id) as connection:
        await connection.execute(
            "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'neon-check')",
            {"id": tenant_id},
        )
    async with system_transaction(app_engine) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all() == []
    async with tenant_transaction(app_engine, tenant_id) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all() == [(tenant_id,)]
        await connection.execute("DELETE FROM workspaces WHERE id = :id", {"id": tenant_id})


@pytest.mark.asyncio
async def test_neon_worker_role_is_restricted_through_pooler() -> None:
    template = os.environ.get("NEON_POOLED_URL")
    password = os.environ.get("RAG_WORKER_PASSWORD")
    if not template or not password:
        pytest.skip("Neon pooled credentials are not configured.")
    settings = Settings(
        environment="test",
        database_url=SecretStr(_pooled_engine_url("rag_worker", password)),
        database_pool_size=1,
    )
    engine = create_database_engine(settings)
    assert engine is not None
    try:
        async with engine.connect() as connection:
            role = (
                await connection.execute(
                    text(
                        "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
                        "WHERE rolname = current_user"
                    )
                )
            ).one()
            assert role == ("rag_worker", False, False)
            assert await connection.scalar(text("SELECT 1")) == 1
            with pytest.raises(DBAPIError):
                await connection.execute(text("SELECT id FROM workspaces"))
    finally:
        await engine.dispose()
