import os
import uuid
from collections.abc import AsyncIterator, Iterator

import psycopg
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.core.config import Settings
from rag_platform.db.engine import create_database_engine
from rag_platform.db.guards import tenant_table_violations
from rag_platform.db.transactions import (
    system_transaction,
    tenant_transaction,
    user_transaction,
)

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def engine(test_database_url: str) -> AsyncIterator[AsyncEngine]:
    settings = Settings(
        environment="test", database_url=SecretStr(test_database_url), database_pool_size=1
    )
    database_engine = create_database_engine(settings)
    assert database_engine is not None
    try:
        yield database_engine
    finally:
        await database_engine.dispose()


@pytest.fixture(scope="session")
def test_database_url() -> Iterator[str]:
    admin_url_text = os.environ.get("DATABASE_ADMIN_URL")
    app_url_text = os.environ.get("DATABASE_URL")
    app_password = os.environ.get("RAG_APP_PASSWORD")
    if not admin_url_text or not app_url_text or not app_password:
        if os.environ.get("REQUIRE_DB_TESTS") == "1":
            pytest.fail(
                "DATABASE_ADMIN_URL, DATABASE_URL, and RAG_APP_PASSWORD are required for db tests."
            )
        pytest.skip("Local database URLs are not configured.")

    admin_url = make_url(admin_url_text)
    app_url = make_url(app_url_text)
    if app_url.password != app_password:
        pytest.fail("DATABASE_URL credentials do not match RAG_APP_PASSWORD.")
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if admin_url.host not in local_hosts or app_url.host not in local_hosts:
        pytest.fail("db tests accept only a local PostgreSQL connection.")
    if admin_url.drivername == "postgresql":
        admin_url = admin_url.set(drivername="postgresql+psycopg")

    database_name = f"rag_test_{uuid.uuid4().hex}"
    admin_psycopg_url = admin_url.set(drivername="postgresql").render_as_string(hide_password=False)
    app_test_url = app_url.set(database=database_name)
    if app_test_url.drivername == "postgresql":
        app_test_url = app_test_url.set(drivername="postgresql+psycopg")

    with psycopg.connect(admin_psycopg_url, autocommit=True, prepare_threshold=None) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
        conn.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO rag_app").format(sql.Identifier(database_name))
        )

    previous_admin = os.environ.get("DATABASE_ADMIN_URL")
    os.environ["DATABASE_ADMIN_URL"] = admin_url.set(database=database_name).render_as_string(
        hide_password=False
    )
    try:
        command.upgrade(Config("alembic.ini"), "head")
    finally:
        if previous_admin is None:
            os.environ.pop("DATABASE_ADMIN_URL", None)
        else:
            os.environ["DATABASE_ADMIN_URL"] = previous_admin

    try:
        yield app_test_url.render_as_string(hide_password=False)
    finally:
        with psycopg.connect(admin_psycopg_url, autocommit=True, prepare_threshold=None) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )


async def create_workspace(
    engine: AsyncEngine,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    name: str,
) -> None:
    async with system_transaction(engine) as connection:
        await connection.execute(
            "INSERT INTO users (id, kind) VALUES (:id, 'registered')", {"id": user_id}
        )
    async with tenant_transaction(engine, workspace_id) as connection:
        await connection.execute(
            "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', :name)",
            {"id": workspace_id, "name": name},
        )
        await connection.execute(
            "INSERT INTO memberships (tenant_id, user_id, role) "
            "VALUES (:tenant_id, :user_id, 'owner')",
            {"tenant_id": workspace_id, "user_id": user_id},
        )


@pytest.mark.asyncio
async def test_unset_context_fails_closed_and_user_context_is_read_only(
    engine: AsyncEngine,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    other_workspace, other_user = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, workspace_id, user_id, name="workspace-a")
    await create_workspace(engine, other_workspace, other_user, name="workspace-b")

    async with system_transaction(engine) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all() == []
        assert (await connection.execute("SELECT id FROM memberships")).all() == []
    async with user_transaction(engine, user_id) as connection:
        visible = (await connection.execute("SELECT id FROM workspaces")).all()
        assert [row[0] for row in visible] == [workspace_id]
        assert len((await connection.execute("SELECT id FROM memberships")).all()) == 1
        assert (
            await connection.execute(
                "UPDATE workspaces SET name = 'blocked' WHERE id = :id", {"id": workspace_id}
            )
        ).rowcount == 0
        assert (
            await connection.execute(
                "DELETE FROM memberships WHERE tenant_id = :tenant_id",
                {"tenant_id": workspace_id},
            )
        ).rowcount == 0
    with pytest.raises(DBAPIError):
        async with user_transaction(engine, user_id) as connection:
            await connection.execute(
                "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'blocked')",
                {"id": uuid.uuid4()},
            )


@pytest.mark.asyncio
async def test_tenant_isolation_and_with_check(engine: AsyncEngine) -> None:
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_a, user_a, name="a")
    await create_workspace(engine, tenant_b, user_b, name="b")

    async with tenant_transaction(engine, tenant_a) as connection:
        rows = (await connection.execute("SELECT id FROM workspaces ORDER BY id")).all()
        assert [row[0] for row in rows] == [tenant_a]
        assert (
            await connection.execute(
                "UPDATE workspaces SET name = 'blocked' WHERE id = :id", {"id": tenant_b}
            )
        ).rowcount == 0
        hidden_delete = await connection.execute(
            "DELETE FROM workspaces WHERE id = :id", {"id": tenant_b}
        )
        assert hidden_delete.rowcount == 0
    with pytest.raises(DBAPIError):
        async with tenant_transaction(engine, tenant_a) as connection:
            await connection.execute(
                "INSERT INTO memberships (tenant_id, user_id, role) "
                "VALUES (:tenant_id, :user_id, 'owner')",
                {"tenant_id": tenant_b, "user_id": user_a},
            )
    with pytest.raises(DBAPIError):
        async with tenant_transaction(engine, tenant_a) as connection:
            await connection.execute(
                "UPDATE memberships SET tenant_id = :tenant_b WHERE tenant_id = :tenant_a",
                {"tenant_b": tenant_b, "tenant_a": tenant_a},
            )
    with pytest.raises(DBAPIError):
        async with tenant_transaction(engine, tenant_a) as connection:
            await connection.execute(
                "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'blocked')",
                {"id": tenant_b},
            )


@pytest.mark.asyncio
async def test_context_does_not_carry_across_reused_connection(engine: AsyncEngine) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, workspace_id, user_id, name="hygiene")
    async with tenant_transaction(engine, workspace_id) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all()
    async with system_transaction(engine) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all() == []

    with pytest.raises(RuntimeError):
        async with tenant_transaction(engine, workspace_id):
            raise RuntimeError("rollback")
    async with system_transaction(engine) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all() == []


@pytest.mark.asyncio
async def test_uuid_validation_happens_before_database_access(engine: AsyncEngine) -> None:
    with pytest.raises(ValueError):
        async with tenant_transaction(engine, "not-a-uuid; DROP TABLE users"):
            pass


@pytest.mark.asyncio
async def test_role_privileges_and_tenant_table_guard(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        role = (
            await connection.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            )
        ).one()
        assert role == ("rag_app", False, False)
        assert not (
            await connection.execute(
                text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
            )
        ).scalar_one()
        result = await connection.execute(
            text(
                """SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                          (SELECT count(*) FROM pg_policies p
                           WHERE p.schemaname = n.nspname AND p.tablename = c.relname),
                          EXISTS (
                              SELECT 1 FROM aclexplode(
                                  coalesce(c.relacl, acldefault('r', c.relowner))
                              ) a
                              WHERE a.grantee = 0
                          )
                   FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'public' AND c.relkind = 'r'
                     AND EXISTS (SELECT 1 FROM information_schema.columns col
                                 WHERE col.table_schema = n.nspname AND col.table_name = c.relname
                                   AND col.column_name = 'tenant_id')"""
            )
        )
        assert tenant_table_violations([tuple(row) for row in result.all()]) == []
        owned_objects = await connection.scalar(
            text(
                "SELECT count(*) FROM pg_class WHERE relowner = "
                "(SELECT oid FROM pg_roles WHERE rolname = current_user)"
            )
        )
        assert owned_objects == 0
        assert not await connection.scalar(
            text("SELECT has_table_privilege('rag_worker', 'workspaces', 'SELECT')")
        )
        assert not await connection.scalar(
            text("SELECT has_table_privilege(current_user, 'identities', 'DELETE')")
        )


def test_tenant_table_guard_meta_test_detects_unprotected_table() -> None:
    assert tenant_table_violations([("unprotected_fixture", False, False, 0, True)]) == [
        "unprotected_fixture"
    ]
