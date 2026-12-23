import hashlib
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.dependencies import purge_expired
from rag_platform.core.config import Settings
from rag_platform.db.engine import create_database_engine
from rag_platform.db.transactions import (
    system_transaction,
    tenant_transaction,
    user_transaction,
)
from rag_platform.main import create_app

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


@pytest.mark.asyncio
async def test_neon_guest_session_lookup_and_purge(app_engine: AsyncEngine) -> None:
    settings = Settings(
        environment="test",
        database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
        public_base_url="https://app.example",
        database_pool_size=1,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://app.example"
        ) as client:
            created = await client.post(
                "/api/auth/guest", headers={"Origin": settings.public_base_url}
            )
            assert created.status_code == 201
            token = created.cookies.get("__Host-rag_session")
            assert token
            assert (await client.get("/api/auth/session")).json()["authenticated"] is True

            engine = app.state.engine
            assert engine is not None
            async with system_transaction(engine) as connection:
                result = await connection.execute(
                    "SELECT user_id FROM sessions WHERE token_hash=:hash",
                    {"hash": hashlib.sha256(token.encode()).digest()},
                )
                user_id = result.scalar_one()
            async with user_transaction(engine, user_id) as connection:
                result = await connection.execute(
                    "SELECT tenant_id FROM memberships WHERE user_id=:user_id",
                    {"user_id": user_id},
                )
                tenant_id = result.scalar_one()

            now = datetime.now(UTC)
            async with system_transaction(engine) as connection:
                await connection.execute(
                    "UPDATE users SET created_at=:created,expires_at=:expired WHERE id=:user_id",
                    {
                        "created": now - timedelta(days=2),
                        "expired": now - timedelta(seconds=1),
                        "user_id": user_id,
                    },
                )
            async with tenant_transaction(engine, tenant_id, user_id) as connection:
                await connection.execute(
                    "UPDATE workspaces SET created_at=:created, expires_at=:expired "
                    "WHERE id=:tenant_id",
                    {
                        "created": now - timedelta(days=2),
                        "expired": now - timedelta(seconds=1),
                        "tenant_id": tenant_id,
                    },
                )
            assert await purge_expired(engine, now=now) == 1
            assert (await client.get("/api/auth/session")).json()["authenticated"] is False
