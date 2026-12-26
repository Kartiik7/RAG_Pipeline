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
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.dependencies import purge_expired
from rag_platform.core.config import Settings
from rag_platform.db.engine import create_database_engine
from rag_platform.db.guards import (
    IDENTITY_EXCEPTION_TABLES,
    TENANT_ROOT_TABLES,
    cross_tenant_policy_tables,
    tenant_table_violations,
    unclassified_unscoped_tables,
)
from rag_platform.db.transactions import (
    system_transaction,
    tenant_transaction,
    user_transaction,
)
from rag_platform.jobs.queue import claim_next, complete, heartbeat, schedule_retry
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


async def _create_workspace(
    engine: AsyncEngine,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    async with system_transaction(engine) as connection:
        await connection.execute(
            "INSERT INTO users (id, kind) VALUES (:id, 'registered')", {"id": user_id}
        )
    async with tenant_transaction(engine, tenant_id, user_id) as connection:
        await connection.execute(
            "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'worker-check')",
            {"id": tenant_id},
        )
        await connection.execute(
            "INSERT INTO memberships (tenant_id, user_id, role) VALUES (:tenant, :user, 'owner')",
            {"tenant": tenant_id, "user": user_id},
        )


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
            f"Neon server_version={version}; local_postgres_image_major=17; "
            f"role={role[0]} superuser={role[1]} bypassrls={role[2]}"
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
async def test_neon_pool_context_hygiene_and_catalog_guard(app_engine: AsyncEngine) -> None:
    tenant_id = uuid.uuid4()
    async with tenant_transaction(app_engine, tenant_id) as connection:
        await connection.execute(
            "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'pool-check')",
            {"id": tenant_id},
        )
    # pool_size=1 makes this no-context transaction reuse the prior connection.
    async with system_transaction(app_engine) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all() == []
    async with tenant_transaction(app_engine, tenant_id) as connection:
        await connection.execute("DELETE FROM workspaces WHERE id=:id", {"id": tenant_id})

    async with app_engine.connect() as connection:
        catalog_rows = await connection.execute(
            text(
                """SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                          (SELECT count(*) FROM pg_policies p
                           WHERE p.schemaname=n.nspname AND p.tablename=c.relname),
                          EXISTS (SELECT 1 FROM aclexplode(
                              coalesce(c.relacl, acldefault('r', c.relowner))) a
                              WHERE a.grantee=0)
                   FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                   WHERE n.nspname='public' AND c.relname=ANY(:names)"""
            ),
            {"names": list(TENANT_ROOT_TABLES | {"memberships"})},
        )
        rows = [tuple(row) for row in catalog_rows.all()]
        assert {row[0] for row in rows} == TENANT_ROOT_TABLES | {"memberships"}
        assert tenant_table_violations(rows) == []
        unscoped = await connection.execute(
            text(
                """SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                   WHERE n.nspname='public' AND c.relkind='r' AND c.relname<>'alembic_version'
                     AND NOT EXISTS (SELECT 1 FROM information_schema.columns col
                       WHERE col.table_schema=n.nspname AND col.table_name=c.relname
                         AND col.column_name='tenant_id')"""
            )
        )
        unscoped_names = [row[0] for row in unscoped.all()]
        assert set(unscoped_names) - TENANT_ROOT_TABLES == IDENTITY_EXCEPTION_TABLES
        assert unclassified_unscoped_tables(unscoped_names) == []


@pytest.mark.asyncio
async def test_neon_worker_role_is_restricted_through_pooler(app_engine: AsyncEngine) -> None:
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
            assert (await connection.execute(text("SELECT id FROM workspaces"))).all() == []
            assert (await connection.execute(text("SELECT id FROM memberships"))).all() == []
            assert await connection.scalar(text("SELECT count(*) FROM jobs")) >= 0
            policies = await connection.execute(
                text(
                    "SELECT tablename, qual, with_check FROM pg_policies "
                    "WHERE schemaname='public' AND 'rag_worker'=ANY(roles)"
                )
            )
            assert cross_tenant_policy_tables([tuple(row) for row in policies.all()]) == {"jobs"}

        tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
        await _create_workspace(app_engine, tenant_id, user_id)
        async with tenant_transaction(engine, tenant_id, user_id) as connection:
            assert (await connection.execute("SELECT id FROM workspaces")).all() == [(tenant_id,)]
        async with system_transaction(engine) as connection:
            assert (await connection.execute("SELECT id FROM workspaces")).all() == []
        async with tenant_transaction(app_engine, tenant_id, user_id) as connection:
            await connection.execute("DELETE FROM workspaces WHERE id=:id", {"id": tenant_id})
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_neon_worker_claim_heartbeat_retry_and_fencing(app_engine: AsyncEngine) -> None:
    password = os.environ.get("RAG_WORKER_PASSWORD")
    if not password:
        pytest.skip("Neon worker password is not configured.")
    worker_engine = create_database_engine(
        Settings(
            environment="test",
            database_url=SecretStr(_pooled_engine_url("rag_worker", password)),
            database_pool_size=1,
        )
    )
    assert worker_engine is not None
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await _create_workspace(app_engine, tenant_id, user_id)
    now = datetime.now(UTC)
    try:
        async with tenant_transaction(app_engine, tenant_id) as connection:
            await connection.execute(
                "INSERT INTO jobs (tenant_id, type, payload, request_id, run_after) "
                "VALUES (:tenant, 'neon.queue-check', '{}'::jsonb, 'neon-queue-check', :now)",
                {"tenant": tenant_id, "now": now},
            )
        first = await claim_next(worker_engine, "neon-worker-a", now=now)
        assert first is not None and first.attempts == 1
        assert await heartbeat(
            worker_engine, first, "neon-worker-a", now=now + timedelta(seconds=1)
        )
        assert await schedule_retry(
            worker_engine,
            first,
            "neon-worker-a",
            "transient_error",
            now=now + timedelta(seconds=2),
            delay_seconds=0,
        )
        second = await claim_next(worker_engine, "neon-worker-b", now=now + timedelta(seconds=2))
        assert second is not None and second.id == first.id and second.attempts == 2
        assert not await complete(
            worker_engine, first, "neon-worker-a", now=now + timedelta(seconds=3)
        )
        assert await complete(
            worker_engine, second, "neon-worker-b", now=now + timedelta(seconds=3)
        )
    finally:
        async with tenant_transaction(app_engine, tenant_id, user_id) as connection:
            await connection.execute("DELETE FROM workspaces WHERE id=:id", {"id": tenant_id})
        await worker_engine.dispose()


@pytest.mark.asyncio
async def test_neon_worker_purge_removes_expired_guest_and_preserves_live_tenant(
    app_engine: AsyncEngine,
) -> None:
    password = os.environ.get("RAG_WORKER_PASSWORD")
    if not password:
        pytest.skip("Neon worker password is not configured.")
    worker_engine = create_database_engine(
        Settings(
            environment="test",
            database_url=SecretStr(_pooled_engine_url("rag_worker", password)),
            database_pool_size=1,
        )
    )
    assert worker_engine is not None
    now = datetime.now(UTC)
    expired_user, live_user = uuid.uuid4(), uuid.uuid4()
    expired_tenant, live_tenant = uuid.uuid4(), uuid.uuid4()
    async with system_transaction(app_engine) as connection:
        await connection.execute(
            "INSERT INTO users (id, kind, created_at, expires_at) "
            "VALUES (:expired_user, 'guest', :created, :expired), "
            "(:live_user, 'registered', :created, NULL)",
            {
                "expired_user": expired_user,
                "live_user": live_user,
                "created": now - timedelta(days=2),
                "expired": now - timedelta(seconds=1),
            },
        )
        await connection.execute(
            "INSERT INTO sessions (user_id, token_hash, csrf_token, created_at, last_seen_at, "
            "expires_at) VALUES (:expired_user, :expired_hash, 'expired', :created, :created, "
            ":expired), (:live_user, :live_hash, 'live', :created, :created, :live_expiry)",
            {
                "expired_user": expired_user,
                "live_user": live_user,
                "expired_hash": hashlib.sha256(uuid.uuid4().bytes).digest(),
                "live_hash": hashlib.sha256(uuid.uuid4().bytes).digest(),
                "created": now - timedelta(days=2),
                "expired": now - timedelta(seconds=1),
                "live_expiry": now + timedelta(days=1),
            },
        )
    for tenant_id, user_id, kind, expiry in (
        (expired_tenant, expired_user, "guest", now - timedelta(seconds=1)),
        (live_tenant, live_user, "personal", None),
    ):
        async with tenant_transaction(app_engine, tenant_id, user_id) as connection:
            await connection.execute(
                "INSERT INTO workspaces (id, kind, name, created_at, expires_at) "
                "VALUES (:tenant, :kind, 'neon-purge-check', :created, :expiry)",
                {
                    "tenant": tenant_id,
                    "kind": kind,
                    "created": now - timedelta(days=2),
                    "expiry": expiry,
                },
            )
            await connection.execute(
                "INSERT INTO memberships (tenant_id, user_id, role) "
                "VALUES (:tenant, :user, 'owner')",
                {"tenant": tenant_id, "user": user_id},
            )
    try:
        await purge_expired(worker_engine, now=now, batch_size=1000)
        async with system_transaction(app_engine) as connection:
            assert (
                await connection.execute(
                    "SELECT id FROM users WHERE id=:user", {"user": expired_user}
                )
            ).all() == []
            assert (
                await connection.execute("SELECT id FROM users WHERE id=:user", {"user": live_user})
            ).all() == [(live_user,)]
            assert (
                await connection.execute(
                    "SELECT expires_at FROM sessions WHERE user_id=:user", {"user": live_user}
                )
            ).all() == [(now + timedelta(days=1),)]
        async with tenant_transaction(app_engine, live_tenant, live_user) as connection:
            assert (await connection.execute("SELECT id FROM workspaces")).all() == [(live_tenant,)]
    finally:
        async with tenant_transaction(app_engine, live_tenant, live_user) as connection:
            await connection.execute("DELETE FROM workspaces WHERE id=:id", {"id": live_tenant})
        # Expired tenant/user rows are removed by the worker purge; cleanup remains safe if the
        # purge failed before it reached this test's guest.
        async with tenant_transaction(app_engine, expired_tenant, expired_user) as connection:
            await connection.execute("DELETE FROM workspaces WHERE id=:id", {"id": expired_tenant})
        async with system_transaction(app_engine) as connection:
            await connection.execute("DELETE FROM users WHERE id=:id", {"id": expired_user})
            await connection.execute("DELETE FROM users WHERE id=:id", {"id": live_user})
        await worker_engine.dispose()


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
