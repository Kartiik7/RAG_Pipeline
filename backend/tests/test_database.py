import asyncio
import base64
import hashlib
import os
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import psycopg
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from psycopg import sql
from pydantic import BaseModel, SecretStr
from qdrant_client import QdrantClient, models
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.dependencies import Principal, consume_quota, purge_expired, resolve_tenant
from rag_platform.core.config import Settings, WorkerSettings
from rag_platform.core.errors import ApiError
from rag_platform.core.request_context import request_id_var
from rag_platform.db.engine import create_database_engine, create_worker_engine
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
from rag_platform.documents.worker import DeleteDocumentPayload, register_document_jobs
from rag_platform.indexing.embeddings import FakeEmbedder
from rag_platform.indexing.index import (
    collection_name,
    count_version,
    ensure_collection,
    tenant_filter,
)
from rag_platform.indexing.publisher import publish_chunked_version
from rag_platform.indexing.reconcile import reconcile_index
from rag_platform.ingestion import worker as ingestion_worker
from rag_platform.ingestion.contracts import IngestPayload
from rag_platform.jobs.enqueue import enqueue_job
from rag_platform.jobs.queue import (
    claim_next,
    complete,
    fail_permanent,
    heartbeat,
    recover_expired_leases,
    schedule_retry,
)
from rag_platform.jobs.registry import (
    JobContext,
    JobDefinition,
    JobRegistry,
    PermanentJobError,
    TransientJobError,
)
from rag_platform.jobs.wake import wake_worker
from rag_platform.main import create_app
from rag_platform.worker.runtime import WorkerRuntime

pytestmark = pytest.mark.db


def _worker_settings(test_database_url: str) -> WorkerSettings:
    worker_url = make_url(test_database_url).set(
        username="rag_worker", password=os.environ["RAG_WORKER_PASSWORD"]
    )
    return WorkerSettings(
        environment="test",
        worker_database_url=SecretStr(worker_url.render_as_string(hide_password=False)),
    )


def _worker_engine(test_database_url: str) -> AsyncEngine:
    return create_worker_engine(_worker_settings(test_database_url))


class _FakeClock:
    def __init__(self, instant: datetime) -> None:
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant

    def advance(self, seconds: float) -> None:
        self.instant += timedelta(seconds=seconds)


class _EmptyJobPayload(BaseModel):
    pass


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
        admin_url = make_url(os.environ["DATABASE_ADMIN_URL"]).set(
            drivername="postgresql", database=make_url(test_database_url).database
        )
        with psycopg.connect(
            admin_url.render_as_string(hide_password=False), autocommit=True
        ) as connection:
            connection.execute(
                "TRUNCATE TABLE users, identities, workspaces, memberships, sessions, "
                "auth_flows, quota_usage, jobs, documents, document_versions, chunks, "
                "stored_blobs CASCADE"
            )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows event-loop compatibility check")
def test_async_psycopg_requires_selector_event_loop_on_windows(test_database_url: str) -> None:
    settings = Settings(environment="test", database_url=SecretStr(test_database_url))
    proactor_loop_name = "ProactorEventLoop"
    proactor_event_loop = getattr(asyncio, proactor_loop_name)

    async def query() -> int | None:
        database_engine = create_database_engine(settings)
        assert database_engine is not None
        try:
            async with database_engine.connect() as connection:
                return cast(int | None, await connection.scalar(text("SELECT 1")))
        finally:
            await database_engine.dispose()

    with pytest.raises(DBAPIError) as raised:
        asyncio.run(query(), loop_factory=proactor_event_loop)
    assert isinstance(raised.value.orig, psycopg.InterfaceError)
    assert asyncio.run(query(), loop_factory=asyncio.SelectorEventLoop) == 1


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
        migration_config = Config("alembic.ini")
        command.upgrade(migration_config, "head")
        command.downgrade(migration_config, "base")
        command.upgrade(migration_config, "head")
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


def test_alembic_upgrade_head_is_idempotent(test_database_url: str) -> None:
    app_url = make_url(test_database_url)
    admin_url = make_url(os.environ["DATABASE_ADMIN_URL"]).set(
        drivername="postgresql", database=app_url.database
    )
    migration_config = Config("alembic.ini")
    with psycopg.connect(
        admin_url.render_as_string(hide_password=False), prepare_threshold=None
    ) as conn:
        before = conn.execute(
            "SELECT (SELECT version_num FROM alembic_version), "
            "(SELECT count(*) FROM pg_tables WHERE schemaname='public')"
        ).fetchone()
    previous_admin_url = os.environ.get("DATABASE_ADMIN_URL")
    os.environ["DATABASE_ADMIN_URL"] = admin_url.render_as_string(hide_password=False)
    try:
        command.upgrade(migration_config, "head")
    finally:
        if previous_admin_url is None:
            os.environ.pop("DATABASE_ADMIN_URL", None)
        else:
            os.environ["DATABASE_ADMIN_URL"] = previous_admin_url
    with psycopg.connect(
        admin_url.render_as_string(hide_password=False), prepare_threshold=None
    ) as conn:
        after = conn.execute(
            "SELECT (SELECT version_num FROM alembic_version), "
            "(SELECT count(*) FROM pg_tables WHERE schemaname='public')"
        ).fetchone()
    assert after == before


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


async def insert_job(
    engine: AsyncEngine,
    tenant_id: uuid.UUID,
    job_type: str,
    request_id: str,
    *,
    run_after: datetime,
    max_attempts: int = 3,
) -> uuid.UUID:
    async with tenant_transaction(engine, tenant_id) as connection:
        result = await connection.execute(
            "INSERT INTO jobs (tenant_id, type, payload, request_id, run_after, max_attempts) "
            "VALUES (:tenant, :type, '{}'::jsonb, :request, :run_after, :max_attempts) "
            "RETURNING id",
            {
                "tenant": tenant_id,
                "type": job_type,
                "request": request_id,
                "run_after": run_after,
                "max_attempts": max_attempts,
            },
        )
        return cast(uuid.UUID, result.scalar_one())


async def delete_workspace(engine: AsyncEngine, tenant_id: uuid.UUID) -> None:
    async with tenant_transaction(engine, tenant_id) as connection:
        await connection.execute("DELETE FROM workspaces WHERE id=:tenant", {"tenant": tenant_id})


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
        visible_ids = {row[0] for row in visible}
        assert workspace_id in visible_ids
        assert other_workspace not in visible_ids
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
    async with user_transaction(engine, other_user) as connection:
        other_visible = {
            row[0] for row in (await connection.execute("SELECT id FROM workspaces")).all()
        }
        assert other_workspace in other_visible
        assert workspace_id not in other_visible
    with pytest.raises(DBAPIError):
        async with user_transaction(engine, user_id) as connection:
            await connection.execute(
                "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'blocked')",
                {"id": uuid.uuid4()},
            )


@pytest.mark.asyncio
async def test_guest_session_creation_session_lookup_and_csrf_logout(
    test_database_url: str,
) -> None:
    settings = Settings(
        environment="local",
        database_url=SecretStr(test_database_url),
        database_pool_size=1,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://localhost:8000"
        ) as client:
            ready = await client.get("/api/readyz")
            assert ready.status_code == 200
            assert ready.json() == {"status": "ok", "checks": {"postgres": "ok"}}
            created = await client.post(
                "/api/auth/guest", headers={"Origin": settings.public_base_url}
            )
            assert created.status_code == 201
            body = created.json()
            assert body["authenticated"] is True
            assert body["user"]["kind"] == "guest"
            assert body["workspace"]["kind"] == "guest"
            assert body["session_expires_at"]
            cookie_name = "rag_session"
            cookie = created.cookies.get(cookie_name)
            assert cookie and len(cookie) == 43
            set_cookie = created.headers["set-cookie"].lower()
            assert "httponly" in set_cookie
            assert "samesite=lax" in set_cookie
            assert "path=/" in set_cookie
            assert "secure" not in set_cookie
            assert "domain=" not in set_cookie
            session = await client.get("/api/auth/session")
            assert session.status_code == 200
            assert session.json()["authenticated"] is True
            csrf = session.json()["csrf_token"]
            client.cookies.set("rag_session", cookie[:-1] + ("A" if cookie[-1] != "A" else "B"))
            assert (await client.get("/api/auth/session")).json()["authenticated"] is False
            client.cookies.set("rag_session", cookie)
            denied = await client.post(
                "/api/auth/logout", headers={"Origin": settings.public_base_url}
            )
            assert denied.status_code == 403
            logged_out = await client.post(
                "/api/auth/logout",
                headers={"Origin": settings.public_base_url, "X-CSRF-Token": csrf},
            )
            assert logged_out.status_code == 204
            assert (await client.get("/api/auth/session")).json()["authenticated"] is False


@pytest.mark.asyncio
async def test_oauth_pkce_first_and_repeat_login_with_mock_provider(
    test_database_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_code = "one-time-code-private"
    provider_token = "provider-token-private"
    client_secret = "oauth-client-secret-private"
    requests: list[httpx.Request] = []

    def provider_response(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": provider_token})
        return httpx.Response(
            200,
            json={"sub": "provider-subject-77", "name": "Google Test User", "email": "ignored"},
        )

    settings = Settings(
        environment="local",
        database_url=SecretStr(test_database_url),
        google_client_id="test-google-client",
        google_client_secret=SecretStr(client_secret),
        api_rate_limit_per_minute=300,
    )
    app = create_app(settings, provider_transport=httpx.MockTransport(provider_response))
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://localhost:8000"
        ) as client:
            login = await client.get("/api/auth/google/login")
            authorization = parse_qs(urlparse(login.headers["location"]).query)
            state = authorization["state"][0]
            assert authorization["scope"] == ["openid profile"]
            assert authorization["code_challenge_method"] == ["S256"]
            verifier = None
            async with system_transaction(app.state.engine) as connection:
                rows = await connection.execute(
                    "SELECT code_verifier FROM auth_flows WHERE state_hash=:hash",
                    {"hash": hashlib.sha256(state.encode()).digest()},
                )
                verifier = rows.scalar_one()
            expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            assert authorization["code_challenge"] == [expected.rstrip(b"=").decode()]

            callback = await client.get(
                "/api/auth/google/callback",
                params={"code": mock_code, "state": state},
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/"
            assert callback.headers["cache-control"] == "no-store"
            session_token = client.cookies.get("rag_session")
            assert session_token
            first_session_token = session_token
            session = await client.get("/api/auth/session")
            assert session.json()["user"]["display_name"] == "Google Test User"

            async with system_transaction(app.state.engine) as connection:
                identity_rows = await connection.execute(
                    "SELECT user_id FROM identities WHERE provider='google' AND subject=:subject",
                    {"subject": "provider-subject-77"},
                )
                user_id = identity_rows.scalar_one()
                raw_token_rows = await connection.execute(
                    "SELECT count(*) FROM sessions WHERE token_hash=:token",
                    {"token": hashlib.sha256(session_token.encode()).digest()},
                )
                assert raw_token_rows.scalar_one() == 1
                saved_data = await connection.execute(
                    """SELECT
                         (SELECT count(*) FROM users WHERE display_name IN
                            (:code,:provider_token,:secret,:session)) +
                         (SELECT count(*) FROM identities WHERE subject IN
                            (:code,:provider_token,:secret,:session)) +
                         (SELECT count(*) FROM sessions WHERE csrf_token IN
                            (:code,:provider_token,:secret,:session)) +
                         (SELECT count(*) FROM auth_flows WHERE code_verifier IN
                            (:code,:provider_token,:secret,:session))""",
                    {
                        "code": mock_code,
                        "provider_token": provider_token,
                        "secret": client_secret,
                        "session": session_token,
                    },
                )
                assert saved_data.scalar_one() == 0

            login_again = await client.get("/api/auth/google/login")
            state_again = parse_qs(urlparse(login_again.headers["location"]).query)["state"][0]
            second = await client.get(
                "/api/auth/google/callback",
                params={"code": "second-code", "state": state_again},
                follow_redirects=False,
            )
            assert second.status_code == 303
            second_session_token = client.cookies.get("rag_session")
            assert second_session_token and second_session_token != first_session_token
            client.cookies.set("rag_session", first_session_token)
            assert (await client.get("/api/auth/session")).json()["authenticated"] is False
            client.cookies.set("rag_session", second_session_token)
            async with system_transaction(app.state.engine) as connection:
                assert (
                    await connection.execute(
                        "SELECT count(*) FROM identities WHERE provider='google' "
                        "AND subject=:subject",
                        {"subject": "provider-subject-77"},
                    )
                ).scalar_one() == 1
                assert (
                    await connection.execute(
                        "SELECT count(*) FROM users WHERE id=:user_id", {"user_id": user_id}
                    )
                ).scalar_one() == 1
            replay = await client.get(
                "/api/auth/google/callback",
                params={"code": "second-code", "state": state_again},
                follow_redirects=False,
            )
            assert replay.headers["location"] == "/?auth_error=authentication_failed"
            assert len(requests) == 4

            responses = [login, callback, session, login_again, second, replay]
            private_values = (
                mock_code,
                provider_token,
                client_secret,
                first_session_token,
                second_session_token,
            )
            for response in responses:
                response_body = response.content.decode()
                for header, value in response.headers.items():
                    if header.lower() == "set-cookie":
                        continue
                    assert all(secret not in value for secret in private_values)
                assert all(secret not in response_body for secret in private_values)
            captured_logs = capsys.readouterr()
            logs = captured_logs.out + captured_logs.err
            for private_value in private_values:
                assert private_value not in logs


@pytest.mark.asyncio
async def test_oauth_callback_rejects_missing_binding_wrong_state_provider_and_expiry(
    test_database_url: str,
) -> None:
    settings = Settings(
        environment="local",
        database_url=SecretStr(test_database_url),
        google_client_id="test-google-client",
        google_client_secret=SecretStr("test-google-secret"),
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        engine = app.state.engine
        assert engine is not None
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://localhost:8000"
        ) as client:
            login = await client.get("/api/auth/google/login")
            missing_binding_state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
            client.cookies.clear()
            missing_binding = await client.get(
                "/api/auth/google/callback",
                params={"code": "code", "state": missing_binding_state},
                follow_redirects=False,
            )
            assert missing_binding.headers["location"] == "/?auth_error=authentication_failed"

            login = await client.get("/api/auth/google/login")
            wrong_binding_state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
            client.cookies.clear()
            client.cookies.set("rag_oauth_flow", "wrong-binding-cookie")
            wrong_binding = await client.get(
                "/api/auth/google/callback",
                params={"code": "code", "state": wrong_binding_state},
                follow_redirects=False,
            )
            assert wrong_binding.headers["location"] == "/?auth_error=authentication_failed"

            login = await client.get("/api/auth/google/login")
            state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
            wrong_state = await client.get(
                "/api/auth/google/callback",
                params={"code": "code", "state": "wrong-state"},
                follow_redirects=False,
            )
            assert wrong_state.headers["location"] == "/?auth_error=authentication_failed"
            mismatch = await client.get(
                "/api/auth/github/callback",
                params={"code": "code", "state": state},
                follow_redirects=False,
            )
            assert mismatch.headers["location"] == "/?auth_error=authentication_failed"

            client.cookies.clear()
            login = await client.get("/api/auth/google/login")
            expired_state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
            browser_cookie = client.cookies.get("rag_oauth_flow")
            assert browser_cookie
            async with system_transaction(engine) as connection:
                await connection.execute(
                    "DELETE FROM auth_flows WHERE state_hash=:state",
                    {"state": hashlib.sha256(expired_state.encode()).digest()},
                )
                await connection.execute(
                    "INSERT INTO auth_flows(browser_binding_hash,state_hash,code_verifier,"
                    "provider,created_at,expires_at) VALUES (:browser,:state,'verifier','google',"
                    "now()-interval '30 minutes',now()-interval '1 minute')",
                    {
                        "browser": hashlib.sha256(browser_cookie.encode()).digest(),
                        "state": hashlib.sha256(expired_state.encode()).digest(),
                    },
                )
            expired = await client.get(
                "/api/auth/google/callback",
                params={"code": "code", "state": expired_state},
                follow_redirects=False,
            )
            assert expired.headers["location"] == "/?auth_error=authentication_failed"

            login = await client.get("/api/auth/google/login")
            denied_state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
            denied = await client.get(
                "/api/auth/google/callback",
                params={"error": "private-provider-message", "state": denied_state},
                follow_redirects=False,
            )
            assert denied.headers["location"] == "/?auth_error=authentication_failed"
            assert "private-provider-message" not in denied.headers["location"]
            missing_code = await client.get(
                "/api/auth/google/callback",
                params={"state": denied_state},
                follow_redirects=False,
            )
            assert missing_code.headers["location"] == "/?auth_error=authentication_failed"


@pytest.mark.asyncio
async def test_concurrent_first_oauth_logins_create_one_identity_and_user(
    test_database_url: str,
) -> None:
    def provider_response(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "short-lived-provider-token"})
        return httpx.Response(200, json={"sub": "concurrent-subject", "name": "Concurrent User"})

    settings = Settings(
        environment="local",
        database_url=SecretStr(test_database_url),
        google_client_id="test-google-client",
        google_client_secret=SecretStr("test-google-secret"),
    )
    app = create_app(settings, provider_transport=httpx.MockTransport(provider_response))
    async with app.router.lifespan_context(app):
        async with (
            AsyncClient(
                transport=ASGITransport(app=app), base_url="http://localhost:8000"
            ) as first,
            AsyncClient(
                transport=ASGITransport(app=app), base_url="http://localhost:8000"
            ) as second,
        ):
            logins = await asyncio.gather(
                first.get("/api/auth/google/login"), second.get("/api/auth/google/login")
            )
            states = [
                parse_qs(urlparse(item.headers["location"]).query)["state"][0] for item in logins
            ]
            callbacks = await asyncio.gather(
                first.get(
                    "/api/auth/google/callback",
                    params={"code": "concurrent-one", "state": states[0]},
                    follow_redirects=False,
                ),
                second.get(
                    "/api/auth/google/callback",
                    params={"code": "concurrent-two", "state": states[1]},
                    follow_redirects=False,
                ),
            )
            assert [response.status_code for response in callbacks] == [303, 303]
        engine = app.state.engine
        assert engine is not None
        async with system_transaction(engine) as connection:
            result = await connection.execute(
                "SELECT count(DISTINCT user_id), count(*) FROM identities "
                "WHERE provider='google' AND subject='concurrent-subject'"
            )
            assert result.one() == (1, 1)


@pytest.mark.asyncio
async def test_registered_session_enforces_idle_and_absolute_expiry_and_throttles_touch(
    test_database_url: str,
) -> None:
    settings = Settings(
        environment="local",
        database_url=SecretStr(test_database_url),
        registered_session_idle_seconds=3600,
        session_touch_interval_seconds=300,
    )
    app = create_app(settings)
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    token = "S" * 43
    async with app.router.lifespan_context(app):
        engine = app.state.engine
        assert engine is not None
        await create_workspace(engine, tenant_id, user_id, name="session-test")
        async with system_transaction(engine) as connection:
            await connection.execute(
                "INSERT INTO sessions(user_id,token_hash,csrf_token,created_at,last_seen_at,"
                "expires_at) VALUES (:u,:h,'csrf',now()-interval '1 hour',"
                "now()-interval '20 minutes',now()+interval '1 day')",
                {"u": user_id, "h": hashlib.sha256(token.encode()).digest()},
            )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://localhost:8000"
        ) as client:
            client.cookies.set("rag_session", token)
            assert (await client.get("/api/auth/session")).json()["authenticated"] is True
            async with system_transaction(engine) as connection:
                touch = (
                    await connection.execute(
                        "SELECT last_seen_at FROM sessions WHERE token_hash=:hash",
                        {"hash": hashlib.sha256(token.encode()).digest()},
                    )
                ).scalar_one()
            assert touch > datetime.now(UTC) - timedelta(minutes=1)
            assert (await client.get("/api/auth/session")).json()["authenticated"] is True
            async with system_transaction(engine) as connection:
                unchanged = (
                    await connection.execute(
                        "SELECT last_seen_at FROM sessions WHERE token_hash=:hash",
                        {"hash": hashlib.sha256(token.encode()).digest()},
                    )
                ).scalar_one()
            assert unchanged == touch
            async with system_transaction(engine) as connection:
                await connection.execute(
                    "UPDATE sessions SET last_seen_at=now()-interval '2 hours' "
                    "WHERE token_hash=:hash",
                    {"hash": hashlib.sha256(token.encode()).digest()},
                )
            assert (await client.get("/api/auth/session")).json()["authenticated"] is False
            absolute_token = "A" * 43
            async with system_transaction(engine) as connection:
                await connection.execute(
                    "INSERT INTO sessions(user_id,token_hash,csrf_token,created_at,last_seen_at,"
                    "expires_at) VALUES (:u,:h,'csrf',now()-interval '2 days',"
                    "now()-interval '1 minute',now()-interval '1 minute')",
                    {"u": user_id, "h": hashlib.sha256(absolute_token.encode()).digest()},
                )
            client.cookies.set("rag_session", absolute_token)
            assert (await client.get("/api/auth/session")).json()["authenticated"] is False


@pytest.mark.asyncio
async def test_quota_upsert_is_atomic_and_enforces_exact_limit(engine: AsyncEngine) -> None:
    results = await asyncio.gather(
        *(consume_quota(engine, "global", "unit-test", 5) for _ in range(12))
    )
    assert sum(results) == 5
    first_day = date(2026, 12, 23)
    next_day = first_day + timedelta(days=1)
    assert await consume_quota(engine, "user:rollover", "questions", 1, today=first_day)
    assert not await consume_quota(engine, "user:rollover", "questions", 1, today=first_day)
    assert await consume_quota(engine, "user:rollover", "questions", 1, today=next_day)
    assert not await consume_quota(engine, "user:rollover", "questions", 1, today=next_day)


@pytest.mark.asyncio
async def test_guest_global_cap_rolls_back_user_workspace_membership_and_session(
    test_database_url: str,
) -> None:
    settings = Settings(
        environment="local",
        database_url=SecretStr(test_database_url),
        guest_sessions_global_per_day=1,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        engine = app.state.engine
        assert engine is not None
        today = datetime.now(UTC).date()
        async with system_transaction(engine) as connection:
            await connection.execute(
                "INSERT INTO quota_usage(subject,quota_name,window_start,count) "
                "VALUES ('global','guest_sessions',:day,1) "
                "ON CONFLICT(subject,quota_name,window_start) DO UPDATE SET count=1",
                {"day": today},
            )
            before = (
                await connection.execute(
                    "SELECT (SELECT count(*) FROM users WHERE kind='guest'), "
                    "(SELECT count(*) FROM workspaces WHERE kind='guest'), "
                    "(SELECT count(*) FROM sessions)"
                )
            ).one()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://localhost:8000"
        ) as client:
            response = await client.post(
                "/api/auth/guest", headers={"Origin": settings.public_base_url}
            )
        assert response.status_code == 429
        assert response.json()["error"]["code"] == "quota_exceeded"
        async with system_transaction(engine) as connection:
            after = (
                await connection.execute(
                    "SELECT (SELECT count(*) FROM users WHERE kind='guest'), "
                    "(SELECT count(*) FROM workspaces WHERE kind='guest'), "
                    "(SELECT count(*) FROM sessions)"
                )
            ).one()
        assert after == before


@pytest.mark.asyncio
async def test_guest_creation_per_ip_limit_isolated_by_client_ip(test_database_url: str) -> None:
    settings = Settings(
        environment="local",
        database_url=SecretStr(test_database_url),
        guest_sessions_per_hour_per_ip=1,
        guest_sessions_per_day_per_ip=10,
        guest_sessions_global_per_day=10,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with (
            AsyncClient(
                transport=ASGITransport(app=app, client=("198.51.100.41", 4100)),
                base_url="http://localhost:8000",
            ) as first_ip,
            AsyncClient(
                transport=ASGITransport(app=app, client=("198.51.100.42", 4100)),
                base_url="http://localhost:8000",
            ) as second_ip,
        ):
            first = await first_ip.post(
                "/api/auth/guest", headers={"Origin": settings.public_base_url}
            )
            limited = await first_ip.post(
                "/api/auth/guest", headers={"Origin": settings.public_base_url}
            )
            unaffected = await second_ip.post(
                "/api/auth/guest", headers={"Origin": settings.public_base_url}
            )
        assert first.status_code == 201
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert "Retry-After" in limited.headers
        assert unaffected.status_code == 201


@pytest.mark.asyncio
async def test_purge_expired_guest_removes_workspace_memberships_and_sessions(
    engine: AsyncEngine,
) -> None:
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    survivor_id, survivor_tenant, other_tenant = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    old_created = now - timedelta(days=3)
    expired = now - timedelta(days=1)
    async with system_transaction(engine) as connection:
        await connection.execute(
            "INSERT INTO users(id,kind,created_at,expires_at) VALUES (:u,'guest',:c,:e)",
            {"u": user_id, "c": old_created, "e": expired},
        )
        await connection.execute(
            "INSERT INTO users(id,kind,created_at,expires_at) VALUES (:u,'registered',:c,:e)",
            {"u": survivor_id, "c": old_created, "e": now + timedelta(days=1)},
        )
        await connection.execute(
            "INSERT INTO sessions(user_id,token_hash,csrf_token,created_at,expires_at) "
            "VALUES (:u,:h,'survivor-csrf',:c,:e)",
            {
                "u": survivor_id,
                "h": hashlib.sha256(b"survivor-token").digest(),
                "c": now,
                "e": now + timedelta(days=1),
            },
        )
    async with tenant_transaction(engine, survivor_tenant, survivor_id) as connection:
        await connection.execute(
            "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'survivor')",
            {"id": survivor_tenant},
        )
        await connection.execute(
            "INSERT INTO memberships (tenant_id, user_id, role) "
            "VALUES (:tenant_id, :user_id, 'owner')",
            {"tenant_id": survivor_tenant, "user_id": survivor_id},
        )
    await create_workspace(engine, other_tenant, uuid.uuid4(), name="other tenant")
    async with tenant_transaction(engine, tenant_id, user_id) as connection:
        await connection.execute(
            "INSERT INTO workspaces(id,kind,name,created_at,expires_at) "
            "VALUES (:t,'guest','expired',:c,:e)",
            {"t": tenant_id, "c": old_created, "e": expired},
        )
        await connection.execute(
            "INSERT INTO memberships(tenant_id,user_id,role) VALUES (:t,:u,'owner')",
            {"t": tenant_id, "u": user_id},
        )
        await connection.execute(
            "INSERT INTO sessions(user_id,token_hash,csrf_token,created_at,expires_at) "
            "VALUES (:u,:h,'csrf',:c,:e)",
            {
                "u": user_id,
                "h": hashlib.sha256(b"purge-token").digest(),
                "c": old_created,
                "e": expired,
            },
        )

    assert await purge_expired(engine, now=now) == 1
    async with system_transaction(engine) as connection:
        assert (
            await connection.execute("SELECT id FROM users WHERE id=:u", {"u": user_id})
        ).first() is None
        assert (
            await connection.execute("SELECT id FROM sessions WHERE user_id=:u", {"u": user_id})
        ).first() is None
        assert (
            await connection.execute("SELECT id FROM users WHERE id=:u", {"u": survivor_id})
        ).scalar_one() == survivor_id
        assert (
            await connection.execute(
                "SELECT count(*) FROM sessions WHERE user_id=:u AND expires_at>:now",
                {"u": survivor_id, "now": now},
            )
        ).scalar_one() == 1
    async with tenant_transaction(engine, survivor_tenant, survivor_id) as connection:
        assert (
            await connection.execute(
                "SELECT id FROM workspaces WHERE id=:t", {"t": survivor_tenant}
            )
        ).scalar_one() == survivor_tenant
    async with tenant_transaction(engine, other_tenant) as connection:
        assert (
            await connection.execute("SELECT id FROM workspaces WHERE id=:t", {"t": other_tenant})
        ).scalar_one() == other_tenant
    async with user_transaction(engine, user_id) as connection:
        assert (
            await connection.execute(
                "SELECT id FROM memberships WHERE tenant_id=:t", {"t": tenant_id}
            )
        ).all() == []


@pytest.mark.asyncio
async def test_demo_workspace_resolves_for_read_and_rejects_writes(engine: AsyncEngine) -> None:
    user_id, own_tenant, demo_tenant = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, own_tenant, user_id, name="own")
    async with tenant_transaction(engine, demo_tenant) as connection:
        await connection.execute(
            "INSERT INTO workspaces(id,kind,name) VALUES (:id,'demo','Demo workspace')",
            {"id": demo_tenant},
        )
    principal = Principal(
        user_id=user_id,
        session_id=uuid.uuid4(),
        user_kind="registered",
        csrf_token="csrf",
        workspace_id=own_tenant,
        workspace_kind="personal",
        workspace_name="own",
    )
    context = await resolve_tenant(principal, "demo", engine=engine)
    assert context.tenant_id == demo_tenant
    assert context.read_only is True
    with pytest.raises(ApiError) as exc_info:
        await resolve_tenant(principal, "demo", write=True, engine=engine)
    assert getattr(exc_info.value, "code", None) == "forbidden"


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
    async with user_transaction(engine, user_id) as connection:
        visible = {row[0] for row in (await connection.execute("SELECT id FROM workspaces")).all()}
        assert workspace_id in visible
    async with system_transaction(engine) as connection:
        assert (await connection.execute("SELECT id FROM workspaces")).all() == []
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
        unscoped_tables = await connection.execute(
            text(
                """SELECT c.relname
                   FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'public' AND c.relkind = 'r'
                     AND c.relname <> 'alembic_version'
                     AND NOT EXISTS (
                         SELECT 1 FROM information_schema.columns col
                         WHERE col.table_schema = n.nspname
                           AND col.table_name = c.relname
                           AND col.column_name = 'tenant_id'
                     )"""
            )
        )
        identity_names = [row[0] for row in unscoped_tables.all()]
        assert set(identity_names) - TENANT_ROOT_TABLES == IDENTITY_EXCEPTION_TABLES
        assert unclassified_unscoped_tables(identity_names) == []
        root_result = await connection.execute(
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
                   WHERE n.nspname = 'public' AND c.relname = ANY(:names)"""
            ),
            {"names": list(TENANT_ROOT_TABLES)},
        )
        assert tenant_table_violations([tuple(row) for row in root_result.all()]) == []
        owned_objects = await connection.scalar(
            text(
                "SELECT count(*) FROM pg_class WHERE relowner = "
                "(SELECT oid FROM pg_roles WHERE rolname = current_user)"
            )
        )
        assert owned_objects == 0
        assert await connection.scalar(
            text("SELECT has_table_privilege('rag_worker', 'workspaces', 'SELECT')")
        )
        assert await connection.scalar(
            text("SELECT has_table_privilege('rag_worker', 'memberships', 'SELECT')")
        )
        assert await connection.scalar(
            text("SELECT has_column_privilege('rag_worker', 'jobs', 'status', 'UPDATE')")
        )
        for column in ("tenant_id", "type", "payload", "dedupe_key"):
            assert not await connection.scalar(
                text("SELECT has_column_privilege('rag_worker', 'jobs', :column, 'UPDATE')"),
                {"column": column},
            )
        for column in (
            "embedding_model",
            "embedding_revision",
            "embedding_dimension",
            "collection_name",
            "indexed_at",
        ):
            assert await connection.scalar(
                text(
                    "SELECT has_column_privilege('rag_worker', 'document_versions', :column, "
                    "'UPDATE')"
                ),
                {"column": column},
            )
            assert not await connection.scalar(
                text(
                    "SELECT has_column_privilege('rag_app', 'document_versions', :column, 'UPDATE')"
                ),
                {"column": column},
            )
        for column in ("active_version_id", "updated_at"):
            assert await connection.scalar(
                text("SELECT has_column_privilege('rag_worker', 'documents', :column, 'UPDATE')"),
                {"column": column},
            )
        for column in ("tenant_id", "title", "deleted_at"):
            assert not await connection.scalar(
                text("SELECT has_column_privilege('rag_worker', 'documents', :column, 'UPDATE')"),
                {"column": column},
            )
        assert not await connection.scalar(
            text("SELECT has_table_privilege(current_user, 'identities', 'DELETE')")
        )
        worker_policies = await connection.execute(
            text(
                """SELECT tablename, qual, with_check FROM pg_policies
                   WHERE schemaname='public' AND 'rag_worker'=ANY(roles)"""
            )
        )
        policy_rows = [tuple(row) for row in worker_policies.all()]
        assert cross_tenant_policy_tables(policy_rows) == {"jobs"}
        document_update = next(
            row for row in policy_rows if row[0] == "documents" and row[1] and row[2]
        )
        assert "current_tenant_id()" in document_update[1]
        assert "current_tenant_id()" in document_update[2]
        assert "demo" in document_update[1]
        assert "demo" in document_update[2]


@pytest.mark.asyncio
async def test_worker_jobs_are_cross_tenant_but_workspace_data_stays_context_scoped(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    worker_url = make_url(test_database_url).set(
        username="rag_worker",
        password=os.environ["RAG_WORKER_PASSWORD"],
    )
    worker_engine = create_database_engine(
        Settings(
            environment="test",
            database_url=SecretStr(worker_url.render_as_string(hide_password=False)),
        )
    )
    assert worker_engine is not None

    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    async with system_transaction(engine) as connection:
        await connection.execute(
            "INSERT INTO users (id, kind) VALUES (:a, 'registered'), (:b, 'registered')",
            {"a": user_a, "b": user_b},
        )
    for tenant_id, user_id in ((tenant_a, user_a), (tenant_b, user_b)):
        async with tenant_transaction(engine, tenant_id, user_id) as connection:
            await connection.execute(
                "INSERT INTO workspaces (id, kind, name) VALUES (:id, 'personal', 'test')",
                {"id": tenant_id},
            )
            await connection.execute(
                "INSERT INTO memberships (id, tenant_id, user_id, role) "
                "VALUES (:id, :tenant, :user, 'owner')",
                {"id": uuid.uuid4(), "tenant": tenant_id, "user": user_id},
            )
            await connection.execute(
                "INSERT INTO jobs (tenant_id, type, payload, request_id) "
                "VALUES (:tenant, 'test.succeed', '{}'::jsonb, 'worker-rls-test')",
                {"tenant": tenant_id},
            )

    try:
        async with system_transaction(worker_engine) as connection:
            assert (await connection.execute("SELECT id FROM workspaces")).all() == []
            assert (await connection.execute("SELECT id FROM memberships")).all() == []
            assert len((await connection.execute("SELECT id FROM jobs")).all()) == 2
        async with tenant_transaction(worker_engine, tenant_a, user_a) as connection:
            visible_workspaces = {
                row[0] for row in (await connection.execute("SELECT id FROM workspaces")).all()
            }
            assert tenant_a in visible_workspaces
            assert tenant_b not in visible_workspaces
            assert (await connection.execute("SELECT tenant_id FROM memberships")).all() == [
                (tenant_a,)
            ]
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_a)
        await delete_workspace(engine, tenant_b)


@pytest.mark.asyncio
async def test_app_jobs_are_tenant_scoped_and_have_no_update_or_delete_grants(
    engine: AsyncEngine,
) -> None:
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_a, user_a, name="jobs-a")
    await create_workspace(engine, tenant_b, user_b, name="jobs-b")
    try:
        async with tenant_transaction(engine, tenant_a) as connection:
            result = await connection.execute(
                "INSERT INTO jobs (tenant_id, type, payload, request_id) "
                "VALUES (:tenant, 'test.scope', '{}'::jsonb, 'scope-a') RETURNING id",
                {"tenant": tenant_a},
            )
            own_job = result.scalar_one()
            assert (await connection.execute("SELECT tenant_id FROM jobs")).all() == [(tenant_a,)]
        with pytest.raises(DBAPIError):
            async with tenant_transaction(engine, tenant_a) as connection:
                await connection.execute(
                    "INSERT INTO jobs (tenant_id, type, payload, request_id) "
                    "VALUES (:tenant, 'test.scope', '{}'::jsonb, 'scope-b')",
                    {"tenant": tenant_b},
                )
        with pytest.raises(DBAPIError):
            async with tenant_transaction(engine, tenant_a) as connection:
                await connection.execute(
                    "UPDATE jobs SET status='failed' WHERE id=:id", {"id": own_job}
                )
        with pytest.raises(DBAPIError):
            async with tenant_transaction(engine, tenant_a) as connection:
                await connection.execute("DELETE FROM jobs WHERE id=:id", {"id": own_job})
    finally:
        await delete_workspace(engine, tenant_a)
        await delete_workspace(engine, tenant_b)


@pytest.mark.asyncio
async def test_queue_claimers_get_distinct_due_jobs_in_order(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="queue-order")
    now = datetime.now(UTC)
    expected: list[uuid.UUID] = []
    async with tenant_transaction(engine, tenant_id) as connection:
        for index, seconds_ago in enumerate((30, 20, 10)):
            result = await connection.execute(
                "INSERT INTO jobs (tenant_id, type, payload, request_id, run_after) "
                "VALUES (:tenant, 'test.order', '{}'::jsonb, :request, :run_after) "
                "RETURNING id",
                {
                    "tenant": tenant_id,
                    "request": f"order-{index}",
                    "run_after": now - timedelta(seconds=seconds_ago),
                },
            )
            expected.append(result.scalar_one())
        await connection.execute(
            "INSERT INTO jobs (tenant_id, type, payload, request_id, run_after) "
            "VALUES (:tenant, 'test.order', '{}'::jsonb, 'future', :run_after)",
            {"tenant": tenant_id, "run_after": now + timedelta(hours=1)},
        )
    async with tenant_transaction(engine, tenant_id) as connection:
        assert {
            row[0] for row in (await connection.execute("SELECT request_id FROM jobs")).all()
        } == {"order-0", "order-1", "order-2", "future"}

    worker_engine = _worker_engine(test_database_url)
    try:
        async with system_transaction(worker_engine) as connection:
            worker_identity = (
                await connection.execute(
                    "SELECT current_user, has_table_privilege(current_user, 'jobs', 'SELECT'), "
                    "row_security_active('public.jobs')"
                )
            ).one()
            visible_jobs = (
                await connection.execute(
                    "SELECT id, status, attempts, max_attempts, run_after <= :now, request_id "
                    "FROM jobs",
                    {"now": now},
                )
            ).all()
        due_jobs = [row for row in visible_jobs if row[5] != "future"]
        assert len(due_jobs) == 3, (worker_identity, visible_jobs)
        assert all(row[1:5] == ("queued", 0, 3, True) for row in due_jobs)
        claimed = await asyncio.gather(
            *(claim_next(worker_engine, f"worker-{index}", now=now) for index in range(3))
        )
        jobs = [job for job in claimed if job is not None]
        assert len(jobs) == 3
        assert len({job.id for job in jobs}) == 3
        assert {job.id for job in jobs} == set(expected)
        async with system_transaction(worker_engine) as connection:
            await connection.execute(
                "UPDATE jobs SET status='queued', attempts=0, lease_owner=NULL, "
                "lease_expires_at=NULL, heartbeat_at=NULL, started_at=NULL, updated_at=:now "
                "WHERE type='test.order' AND request_id LIKE 'order-%'",
                {"now": now},
            )
        sequential = [
            await claim_next(worker_engine, f"ordered-worker-{index}", now=now)
            for index in range(3)
        ]
        assert [job.id for job in sequential if job is not None] == expected
        assert await claim_next(worker_engine, "worker-extra", now=now) is None
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_enqueue_rolls_back_deduplicates_and_reuses_completed_key(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    class Payload(BaseModel):
        object_id: uuid.UUID

    registry = JobRegistry()
    registry.register("test.enqueue", JobDefinition(Payload, timeout_seconds=5))
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="queue-enqueue")
    payload = {"object_id": str(uuid.uuid4())}
    stored_request_id = request_id_var.set("enqueue-request")
    try:
        with pytest.raises(RuntimeError, match="transaction rollback"):
            async with tenant_transaction(engine, tenant_id) as connection:
                rolled_back = await enqueue_job(
                    connection,
                    tenant_id,
                    "test.enqueue",
                    payload,
                    dedupe_key="same-caller-key",
                    registry=registry,
                )
                assert rolled_back.request_id == "enqueue-request"
                raise RuntimeError("transaction rollback")

        async with tenant_transaction(engine, tenant_id) as connection:
            assert (
                await connection.execute(
                    "SELECT id FROM jobs WHERE tenant_id=:tenant", {"tenant": tenant_id}
                )
            ).all() == []
            first = await enqueue_job(
                connection,
                tenant_id,
                "test.enqueue",
                payload,
                dedupe_key="same-caller-key",
                run_after=datetime.now(UTC) - timedelta(seconds=1),
                registry=registry,
            )
            duplicate = await enqueue_job(
                connection,
                tenant_id,
                "test.enqueue",
                payload,
                dedupe_key="same-caller-key",
                run_after=datetime.now(UTC) - timedelta(seconds=1),
                registry=registry,
            )
            assert first.id == duplicate.id
            assert first.request_id == "enqueue-request"

        worker_engine = _worker_engine(test_database_url)
        try:
            claimed = await claim_next(worker_engine, "enqueue-worker")
            assert claimed is not None and claimed.id == first.id
            assert await complete(worker_engine, claimed, "enqueue-worker")
        finally:
            await worker_engine.dispose()

        async with tenant_transaction(engine, tenant_id) as connection:
            later = await enqueue_job(
                connection,
                tenant_id,
                "test.enqueue",
                payload,
                dedupe_key="same-caller-key",
                run_after=datetime.now(UTC) - timedelta(seconds=1),
                registry=registry,
            )
            assert later.id != first.id
    finally:
        request_id_var.reset(stored_request_id)
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_ingestion_version_and_job_share_one_tenant_transaction(
    engine: AsyncEngine,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="ingestion-atomicity")
    registry = JobRegistry()
    registry.register(
        "document.ingest", JobDefinition(IngestPayload, timeout_seconds=420, max_attempts=3)
    )
    request_token = request_id_var.set("ingestion-atomicity-request")

    async def insert_version(connection: Any) -> tuple[uuid.UUID, uuid.UUID]:
        document_id = uuid.uuid4()
        version_id = uuid.uuid4()
        await connection.execute(
            "INSERT INTO documents(id,tenant_id,title,created_by) "
            "VALUES (:id,:tenant,'fixture.pdf',:user)",
            {"id": document_id, "tenant": tenant_id, "user": user_id},
        )
        await connection.execute(
            """INSERT INTO document_versions(
                   id,tenant_id,document_id,version_number,size_bytes,sha256,storage_key)
               VALUES (:id,:tenant,:document,1,1,:sha,:key)""",
            {
                "id": version_id,
                "tenant": tenant_id,
                "document": document_id,
                "sha": bytes(32),
                "key": f"blobs/{uuid.uuid4().hex}",
            },
        )
        await enqueue_job(
            connection,
            tenant_id,
            "document.ingest",
            IngestPayload(document_id=document_id, version_id=version_id),
            dedupe_key=str(version_id),
            registry=registry,
        )
        return document_id, version_id

    try:
        async with tenant_transaction(engine, tenant_id, user_id) as connection:
            committed_document, committed_version = await insert_version(connection)
        async with tenant_transaction(engine, tenant_id) as connection:
            committed = (
                (
                    await connection.execute(
                        "SELECT payload FROM jobs WHERE type='document.ingest' "
                        "AND tenant_id=:tenant",
                        {"tenant": tenant_id},
                    )
                )
                .mappings()
                .one()
            )
            assert committed["payload"] == {
                "document_id": str(committed_document),
                "version_id": str(committed_version),
            }

        rolled_back_ids: tuple[uuid.UUID, uuid.UUID] | None = None
        with pytest.raises(RuntimeError, match="version and job rollback"):
            async with tenant_transaction(engine, tenant_id, user_id) as connection:
                rolled_back_ids = await insert_version(connection)
                raise RuntimeError("version and job rollback")
        assert rolled_back_ids is not None
        async with tenant_transaction(engine, tenant_id) as connection:
            for table, row_id in zip(
                ("documents", "document_versions"), rolled_back_ids, strict=True
            ):
                assert (
                    await connection.execute(f"SELECT id FROM {table} WHERE id=:id", {"id": row_id})
                ).one_or_none() is None
            assert (
                await connection.execute(
                    "SELECT count(*) FROM jobs WHERE type='document.ingest' AND tenant_id=:tenant",
                    {"tenant": tenant_id},
                )
            ).scalar_one() == 1
    finally:
        request_id_var.reset(request_token)
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_worker_chunk_writes_remain_tenant_scoped(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="chunk-rls")
    document_id, version_id = uuid.uuid4(), uuid.uuid4()
    async with tenant_transaction(engine, tenant_id, user_id) as connection:
        await connection.execute(
            "INSERT INTO documents(id,tenant_id,title,created_by) "
            "VALUES (:id,:tenant,'chunk-test.pdf',:user)",
            {"id": document_id, "tenant": tenant_id, "user": user_id},
        )
        await connection.execute(
            """INSERT INTO document_versions(
                   id,tenant_id,document_id,version_number,size_bytes,sha256,storage_key)
               VALUES (:id,:tenant,:document,1,1,:sha,:key)""",
            {
                "id": version_id,
                "tenant": tenant_id,
                "document": document_id,
                "sha": bytes(32),
                "key": f"blobs/{uuid.uuid4().hex}",
            },
        )
    worker_engine = _worker_engine(test_database_url)
    try:
        values = {
            "tenant": tenant_id,
            "document": document_id,
            "version": version_id,
            "text": "tenant-scoped chunk",
        }
        async with tenant_transaction(worker_engine, tenant_id) as connection:
            await connection.execute(
                """INSERT INTO chunks(
                       tenant_id,document_id,version_id,chunk_index,text,token_count,
                       page_start,page_end,section_path,kind)
                   VALUES (:tenant,:document,:version,0,:text,3,1,1,'{}','paragraph')""",
                values,
            )
        with pytest.raises(DBAPIError):
            async with tenant_transaction(worker_engine, tenant_id) as connection:
                await connection.execute(
                    """INSERT INTO chunks(
                           tenant_id,document_id,version_id,chunk_index,text,token_count,
                           page_start,page_end,section_path,kind)
                       VALUES (:other,:document,:version,1,:text,3,1,1,'{}','paragraph')""",
                    {**values, "other": uuid.uuid4()},
                )
        async with tenant_transaction(engine, tenant_id) as connection:
            assert (
                await connection.execute(
                    "SELECT count(*) FROM chunks WHERE tenant_id=:tenant", {"tenant": tenant_id}
                )
            ).scalar_one() == 1
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_ingestion_unexpected_exception_on_last_attempt_fails_version_with_fixed_code(
    engine: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    document_id, version_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="unexpected-ingest-final-attempt")
    async with tenant_transaction(engine, tenant_id, user_id) as connection:
        await connection.execute(
            "INSERT INTO documents(id,tenant_id,title,created_by) "
            "VALUES (:id,:tenant,'unexpected-test.pdf',:user)",
            {"id": document_id, "tenant": tenant_id, "user": user_id},
        )
        await connection.execute(
            "INSERT INTO document_versions(id,tenant_id,document_id,version_number,size_bytes,"
            "sha256,storage_key) VALUES (:id,:tenant,:document,1,1,:sha,:key)",
            {
                "id": version_id,
                "tenant": tenant_id,
                "document": document_id,
                "sha": bytes(32),
                "key": f"blobs/{uuid.uuid4().hex}",
            },
        )
    worker_engine = _worker_engine(test_database_url)

    async def unexpected_failure(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise RuntimeError("injected unexpected runner failure")

    class _Store:
        def open_stream(self, key: str) -> bytes:
            del key
            return b"stand-in"

    monkeypatch.setattr(ingestion_worker, "copy_and_run", unexpected_failure)
    monkeypatch.setattr(ingestion_worker, "chunker_version", lambda: "hybrid-test-rules-1")
    registry = JobRegistry()
    ingestion_worker.register_ingestion_job(
        registry, cast(Any, _Store()), _worker_settings(test_database_url)
    )
    handler = registry.get("document.ingest").handler
    assert handler is not None
    context = JobContext(worker_engine, uuid.uuid4(), tenant_id, 3, "unexpected-final-attempt")
    try:
        with pytest.raises(PermanentJobError) as failure:
            await handler(
                context,
                IngestPayload(document_id=document_id, version_id=version_id),
            )
        assert failure.value.code == "parse_failed"
        async with tenant_transaction(engine, tenant_id) as connection:
            state = (
                await connection.execute(
                    "SELECT status,failure_code FROM document_versions WHERE id=:version",
                    {"version": version_id},
                )
            ).one()
        assert state == ("failed", "parse_failed")
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_phase_six_enqueue_commit_then_wake_skips_rolled_back_job(
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rag_platform.jobs import wake as wake_module

    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="enqueue-wake-order")
    registry = JobRegistry()
    registry.register("test.enqueue-wake", JobDefinition(_EmptyJobPayload, timeout_seconds=2))
    signal_events: list[str] = []
    calls: list[str] = []

    async def observed_wake(address: str | None) -> None:
        assert address == "worker-test:8765"
        assert signal_events[-1] == "commit"
        calls.append("wake")

    monkeypatch.setattr(wake_module, "wake_worker", observed_wake)
    request_token = request_id_var.set("enqueue-wake-request")
    try:
        with pytest.raises(RuntimeError, match="rollback fixture"):
            async with tenant_transaction(engine, tenant_id) as connection:
                await enqueue_job(
                    connection,
                    tenant_id,
                    "test.enqueue-wake",
                    {},
                    registry=registry,
                )
                signal_events.append("uncommitted")
                raise RuntimeError("rollback fixture")
        assert calls == []

        async with tenant_transaction(engine, tenant_id) as connection:
            await enqueue_job(
                connection,
                tenant_id,
                "test.enqueue-wake",
                {},
                registry=registry,
            )
        signal_events.append("commit")
        await wake_module.wake_worker("worker-test:8765")
        assert calls == ["wake"]
    finally:
        request_id_var.reset(request_token)
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_expired_lease_recovery_fences_stale_attempt_updates(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="queue-fencing")
    async with tenant_transaction(engine, tenant_id) as connection:
        result = await connection.execute(
            "INSERT INTO jobs (tenant_id, type, payload, request_id, run_after) "
            "VALUES (:tenant, 'test.fence', '{}'::jsonb, 'fence', :run_after) RETURNING id",
            {"tenant": tenant_id, "run_after": datetime.now(UTC) - timedelta(seconds=1)},
        )
        job_id = result.scalar_one()

    worker_engine = _worker_engine(test_database_url)
    now = datetime.now(UTC)
    try:
        first = await claim_next(worker_engine, "first-worker", now=now)
        assert first is not None and first.id == job_id and first.attempts == 1
        async with system_transaction(worker_engine) as connection:
            await connection.execute(
                "UPDATE jobs SET lease_expires_at=:expired WHERE id=:id",
                {"expired": now - timedelta(seconds=1), "id": job_id},
            )
        assert await recover_expired_leases(worker_engine, now=now) == 1
        second = await claim_next(worker_engine, "second-worker", now=now)
        assert second is not None and second.attempts == 2
        assert not await heartbeat(worker_engine, first, "first-worker", now=now)
        assert not await complete(worker_engine, first, "first-worker", now=now)
        assert not await schedule_retry(worker_engine, first, "first-worker", "timeout", now=now)
        # A permanent finalizer is also fenced by the attempt and owner fields.
        assert not await fail_permanent(
            worker_engine, first, "first-worker", "permanent_error", now=now
        )
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_worker_purge_removes_expired_guest_and_preserves_live_identity_and_tenant(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    now = datetime.now(UTC)
    expired_user, live_user = uuid.uuid4(), uuid.uuid4()
    expired_tenant, live_tenant = uuid.uuid4(), uuid.uuid4()
    async with system_transaction(engine) as connection:
        await connection.execute(
            "INSERT INTO users (id, kind, created_at, expires_at) "
            "VALUES (:id, 'guest', :created, :expires), (:live, 'registered', :created, NULL)",
            {
                "id": expired_user,
                "live": live_user,
                "created": now - timedelta(days=2),
                "expires": now - timedelta(seconds=1),
            },
        )
        await connection.execute(
            "INSERT INTO sessions (user_id, token_hash, csrf_token, created_at, last_seen_at, "
            "expires_at) "
            "VALUES (:expired, :expired_hash, 'expired-csrf', :created, :created, :expired_at), "
            "(:live, :live_hash, 'live-csrf', :created, :created, :live_at)",
            {
                "expired": expired_user,
                "live": live_user,
                "expired_hash": hashlib.sha256(b"expired-session").digest(),
                "live_hash": hashlib.sha256(b"live-session").digest(),
                "created": now - timedelta(days=2),
                "expired_at": now - timedelta(seconds=1),
                "live_at": now + timedelta(days=1),
            },
        )
    for tenant_id, user_id, kind, expiry in (
        (expired_tenant, expired_user, "guest", now - timedelta(seconds=1)),
        (live_tenant, live_user, "personal", None),
    ):
        async with tenant_transaction(engine, tenant_id, user_id) as connection:
            await connection.execute(
                "INSERT INTO workspaces (id, kind, name, created_at, expires_at) "
                "VALUES (:tenant, :kind, 'purge-test', :created, :expires)",
                {
                    "tenant": tenant_id,
                    "kind": kind,
                    "created": now - timedelta(days=2),
                    "expires": expiry,
                },
            )
            await connection.execute(
                "INSERT INTO memberships (tenant_id, user_id, role) "
                "VALUES (:tenant, :user, 'owner')",
                {"tenant": tenant_id, "user": user_id},
            )

    worker_url = make_url(test_database_url).set(
        username="rag_worker", password=os.environ["RAG_WORKER_PASSWORD"]
    )
    worker_engine = create_database_engine(
        Settings(
            environment="test",
            database_url=SecretStr(worker_url.render_as_string(hide_password=False)),
        )
    )
    assert worker_engine is not None
    try:
        assert await purge_expired(worker_engine, now=now) == 1
        async with system_transaction(engine) as connection:
            assert (
                await connection.execute(
                    "SELECT id FROM users WHERE id=:expired", {"expired": expired_user}
                )
            ).all() == []
            assert (
                await connection.execute("SELECT id FROM users WHERE id=:live", {"live": live_user})
            ).all() == [(live_user,)]
            assert (
                await connection.execute(
                    "SELECT expires_at FROM sessions WHERE user_id=:live", {"live": live_user}
                )
            ).all() == [(now + timedelta(days=1),)]
        async with tenant_transaction(engine, live_tenant, live_user) as connection:
            visible_workspaces = {
                row[0] for row in (await connection.execute("SELECT id FROM workspaces")).all()
            }
            assert live_tenant in visible_workspaces
            assert expired_tenant not in visible_workspaces
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, live_tenant)


@pytest.mark.asyncio
async def test_worker_crash_exhausts_attempts_and_startup_sweep_requeues_expired_lease(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="closing-recovery")
    fake_clock = _FakeClock(datetime.now(UTC))
    worker_settings = _worker_settings(test_database_url)
    worker_engine = create_worker_engine(worker_settings)
    crash_job_id = await insert_job(
        engine,
        tenant_id,
        "test.crash-every-attempt",
        "crash-every-attempt",
        run_after=fake_clock() - timedelta(seconds=1),
        max_attempts=2,
    )
    calls = 0

    async def crash_every_time(context: Any, payload: BaseModel) -> None:
        nonlocal calls
        del context, payload
        calls += 1
        fake_clock.advance(60)
        raise RuntimeError("worker crash simulation")

    registry = JobRegistry()
    registry.register(
        "test.crash-every-attempt",
        JobDefinition(
            _EmptyJobPayload, timeout_seconds=1, max_attempts=2, handler=crash_every_time
        ),
    )
    worker = WorkerRuntime(worker_settings, worker_engine, registry=registry, clock=fake_clock)
    original_retry = worker._retry

    async def advance_after_retry(job: Any, code: str, details: dict[str, Any]) -> None:
        await original_retry(job, code, details)
        fake_clock.advance(600)

    cast(Any, worker)._retry = advance_after_retry
    try:
        await worker.drain()
        assert calls == 2
        async with system_transaction(worker_engine) as connection:
            final_row = (
                await connection.execute(
                    "SELECT status, attempts, last_error_kind, last_error_code "
                    "FROM jobs WHERE id=:id",
                    {"id": crash_job_id},
                )
            ).one()
        assert final_row == ("failed", 2, "transient", "unexpected_error")
        with pytest.raises(DBAPIError):
            async with system_transaction(worker_engine) as connection:
                await connection.execute(
                    "UPDATE jobs SET last_error_code='fake_url_password_sql' WHERE id=:id",
                    {"id": crash_job_id},
                )

        recovery_job_id = await insert_job(
            engine,
            tenant_id,
            "test.startup-recovery",
            "startup-recovery",
            run_after=fake_clock() - timedelta(seconds=1),
        )
        claimed = await claim_next(worker_engine, "crashed-worker", now=fake_clock())
        assert claimed is not None and claimed.id == recovery_job_id
        async with system_transaction(worker_engine) as connection:
            await connection.execute(
                "UPDATE jobs SET lease_expires_at=:expired WHERE id=:id",
                {"expired": fake_clock() - timedelta(seconds=1), "id": recovery_job_id},
            )
        startup_worker = WorkerRuntime(worker_settings, worker_engine, clock=fake_clock)
        await startup_worker.recover()
        async with system_transaction(worker_engine) as connection:
            recovered = (
                await connection.execute(
                    "SELECT status, attempts, last_error_kind, last_error_code "
                    "FROM jobs WHERE id=:id",
                    {"id": recovery_job_id},
                )
            ).one()
        assert recovered == ("queued", 1, "transient", "unexpected_error")
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_heartbeat_lease_loss_and_graceful_shutdown_are_fenced(
    engine: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="closing-heartbeat")
    fake_clock = _FakeClock(datetime.now(UTC))
    worker_settings = _worker_settings(test_database_url)
    worker_engine = create_worker_engine(worker_settings)
    heartbeat_job_id = await insert_job(
        engine, tenant_id, "test.heartbeat", "heartbeat", run_after=fake_clock() - timedelta(1)
    )
    try:
        owner = "heartbeat-worker"
        claimed = await claim_next(worker_engine, owner, now=fake_clock())
        assert claimed is not None and claimed.id == heartbeat_job_id
        async with system_transaction(worker_engine) as connection:
            before = (
                await connection.execute(
                    "SELECT lease_expires_at FROM jobs WHERE id=:id", {"id": heartbeat_job_id}
                )
            ).scalar_one()
        heartbeat_time = fake_clock() + timedelta(seconds=5)
        assert await heartbeat(worker_engine, claimed, owner, now=heartbeat_time, lease_seconds=120)
        async with system_transaction(worker_engine) as connection:
            after = (
                await connection.execute(
                    "SELECT lease_expires_at FROM jobs WHERE id=:id", {"id": heartbeat_job_id}
                )
            ).scalar_one()
        assert after > before

        lost_job_id = await insert_job(
            engine, tenant_id, "test.lease-lost", "lease-lost", run_after=fake_clock()
        )
        handler_started = asyncio.Event()
        handler_cancelled = asyncio.Event()

        async def waiting_handler(context: Any, payload: BaseModel) -> None:
            del context, payload
            handler_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                handler_cancelled.set()

        registry = JobRegistry()
        registry.register(
            "test.lease-lost", JobDefinition(_EmptyJobPayload, 10, handler=waiting_handler)
        )
        lost_worker = WorkerRuntime(
            worker_settings, worker_engine, registry=registry, clock=fake_clock
        )
        lost_job = await claim_next(worker_engine, lost_worker.lease_owner, now=fake_clock())
        assert lost_job is not None and lost_job.id == lost_job_id

        async def report_lost_lease(job: Any, lease_lost: asyncio.Event) -> None:
            del job
            await handler_started.wait()
            lease_lost.set()

        monkeypatch.setattr(lost_worker, "_heartbeat_loop", report_lost_lease)
        await lost_worker.execute(lost_job)
        assert handler_cancelled.is_set()
        async with system_transaction(worker_engine) as connection:
            still_running = (
                await connection.execute(
                    "SELECT status, last_error_kind, last_error_code FROM jobs WHERE id=:id",
                    {"id": lost_job_id},
                )
            ).one()
        assert still_running == ("running", None, None)

        shutdown_job_id = await insert_job(
            engine, tenant_id, "test.shutdown", "shutdown", run_after=fake_clock()
        )
        shutdown_started = asyncio.Event()
        shutdown_cancelled = asyncio.Event()

        async def shutdown_handler(context: Any, payload: BaseModel) -> None:
            del context, payload
            shutdown_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                shutdown_cancelled.set()

        shutdown_registry = JobRegistry()
        shutdown_registry.register(
            "test.shutdown", JobDefinition(_EmptyJobPayload, 10, handler=shutdown_handler)
        )
        process_engine = create_worker_engine(worker_settings)
        process = WorkerRuntime(
            worker_settings, process_engine, registry=shutdown_registry, clock=fake_clock
        )
        start_listener = process.start_listener

        async def ephemeral_listener() -> None:
            await start_listener(host="127.0.0.1", port=0)

        monkeypatch.setattr(process, "start_listener", ephemeral_listener)
        process_task = asyncio.create_task(process.run())
        await asyncio.wait_for(shutdown_started.wait(), timeout=2)
        process.stop_event.set()
        await asyncio.wait_for(process_task, timeout=2)
        assert shutdown_cancelled.is_set()
        async with tenant_transaction(engine, tenant_id) as tenant_connection:
            released = (
                await tenant_connection.execute(
                    "SELECT status, attempts, lease_owner FROM jobs WHERE id=:id",
                    {"id": shutdown_job_id},
                )
            ).one()
        assert released == ("queued", 0, None)
    finally:
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_real_worker_engine_idle_wake_sweep_and_next_run_after(
    engine: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="closing-idle")
    fake_clock = _FakeClock(datetime.now(UTC))
    worker_settings = _worker_settings(test_database_url).model_copy(
        update={"worker_sweep_seconds": 60, "worker_maintenance_seconds": 3600}
    )
    worker_engine = create_worker_engine(worker_settings)
    sql_statements: list[str] = []

    def record_sql(
        connection: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        del connection, cursor, parameters, context, executemany
        sql_statements.append(statement)

    event.listen(worker_engine.sync_engine, "before_cursor_execute", record_sql)
    handler_calls: list[str] = []
    jobs_done = asyncio.Event()

    async def record_handler(context: Any, payload: BaseModel) -> None:
        del payload
        handler_calls.append(context.request_id)
        if len(handler_calls) == 2:
            jobs_done.set()

    registry = JobRegistry()
    registry.register(
        "test.closing-wake", JobDefinition(_EmptyJobPayload, 5, handler=record_handler)
    )
    worker = WorkerRuntime(worker_settings, worker_engine, registry=registry, clock=fake_clock)
    original_start_listener = worker.start_listener

    async def ephemeral_listener() -> None:
        await original_start_listener(host="127.0.0.1", port=0)

    monkeypatch.setattr(worker, "start_listener", ephemeral_listener)
    wait_requests: asyncio.Queue[tuple[int, float]] = asyncio.Queue()
    release_sweep_wait = asyncio.Event()
    release_next_run_after_wait = asyncio.Event()
    release_final_run_after_wait = asyncio.Event()
    wait_number = 0

    async def simulated_wait(timeout: float) -> str:
        nonlocal wait_number
        wait_number += 1
        await wait_requests.put((wait_number, timeout))
        if wait_number == 1:
            await release_sweep_wait.wait()
            fake_clock.advance(timeout)
            return "timeout"
        if wait_number == 2:
            await worker.wake_event.wait()
            worker.wake_event.clear()
            return "wake"
        if wait_number == 3:
            await release_next_run_after_wait.wait()
            fake_clock.advance(timeout)
            return "timeout"
        if wait_number == 4:
            await release_final_run_after_wait.wait()
            fake_clock.advance(timeout)
            return "timeout"
        await worker.wake_event.wait()
        worker.wake_event.clear()
        return "stop"

    monkeypatch.setattr(worker, "_wait_for_activity", simulated_wait)
    original_drain = worker.drain
    drain_count = 0
    sweep_drain_finished = asyncio.Event()
    scheduled_drain_finished = asyncio.Event()

    async def count_drains() -> None:
        nonlocal drain_count
        drain_count += 1
        await original_drain()
        if drain_count == 2:
            sweep_drain_finished.set()
        elif drain_count == 5:
            scheduled_drain_finished.set()

    monkeypatch.setattr(worker, "drain", count_drains)
    process = asyncio.create_task(worker.run())
    try:
        first_wait, first_timeout = await asyncio.wait_for(wait_requests.get(), timeout=2)
        assert first_wait == 1 and first_timeout == pytest.approx(60)
        await insert_job(
            engine,
            tenant_id,
            "test.closing-wake",
            "lost-signal",
            run_after=fake_clock() + timedelta(seconds=30),
        )
        release_sweep_wait.set()  # Deliberately omit the TCP wake; sweep must find the job.
        await asyncio.wait_for(sweep_drain_finished.wait(), timeout=2)
        assert handler_calls == ["lost-signal"]

        second_wait, _ = await asyncio.wait_for(wait_requests.get(), timeout=2)
        assert second_wait == 2
        await insert_job(
            engine,
            tenant_id,
            "test.closing-wake",
            "scheduled-run",
            run_after=fake_clock() + timedelta(seconds=90),
        )
        assert worker._server is not None
        wake_host, wake_port = cast(Any, worker._server).sockets[0].getsockname()[:2]
        await wake_worker(f"{wake_host}:{wake_port}")

        third_wait, third_timeout = await asyncio.wait_for(wait_requests.get(), timeout=2)
        assert third_wait == 3
        assert drain_count == 3  # Startup, sweep recovery, and exactly one signal-triggered drain.
        assert third_timeout == pytest.approx(60)
        release_next_run_after_wait.set()
        fourth_wait, fourth_timeout = await asyncio.wait_for(wait_requests.get(), timeout=2)
        assert fourth_wait == 4
        assert fourth_timeout == pytest.approx(30)
        release_final_run_after_wait.set()
        await asyncio.wait_for(scheduled_drain_finished.wait(), timeout=2)
        assert handler_calls == ["lost-signal", "scheduled-run"]
        worker.stop_event.set()
        worker.wake_event.set()
        await asyncio.wait_for(process, timeout=2)
    finally:
        if not process.done():
            worker.stop_event.set()
            worker.wake_event.set()
            release_next_run_after_wait.set()
            release_final_run_after_wait.set()
            await asyncio.wait_for(process, timeout=2)
        event.remove(worker_engine.sync_engine, "before_cursor_execute", record_sql)
        await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
async def test_real_worker_engine_executes_zero_sql_during_ten_simulated_idle_minutes(
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_settings = _worker_settings(test_database_url)
    worker_engine = create_worker_engine(worker_settings)
    fake_clock = _FakeClock(datetime.now(UTC))
    idle_started = fake_clock()
    sql_statements: list[str] = []

    def record_sql(
        connection: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        del connection, cursor, parameters, context, executemany
        sql_statements.append(statement)

    event.listen(worker_engine.sync_engine, "before_cursor_execute", record_sql)
    worker_settings = worker_settings.model_copy(
        update={"worker_sweep_seconds": 3600, "worker_maintenance_seconds": 3600}
    )
    worker = WorkerRuntime(worker_settings, worker_engine, clock=fake_clock)
    original_start_listener = worker.start_listener

    async def ephemeral_listener() -> None:
        await original_start_listener(host="127.0.0.1", port=0)

    monkeypatch.setattr(worker, "start_listener", ephemeral_listener)
    idle_entered = asyncio.Event()
    allow_shutdown = asyncio.Event()
    statements_at_idle: list[int] = []

    async def ten_minute_idle(timeout: float) -> str:
        del timeout
        fake_clock.advance(600)
        statements_at_idle.append(len(sql_statements))
        idle_entered.set()
        await allow_shutdown.wait()
        return "stop"

    monkeypatch.setattr(worker, "_wait_for_activity", ten_minute_idle)
    process = asyncio.create_task(worker.run())
    try:
        await asyncio.wait_for(idle_entered.wait(), timeout=2)
        assert fake_clock() - idle_started == timedelta(minutes=10)
        assert statements_at_idle
        baseline = statements_at_idle[0]
        await asyncio.sleep(0)
        assert len(sql_statements) == baseline
        worker.stop_event.set()
        allow_shutdown.set()
        await asyncio.wait_for(process, timeout=2)
    finally:
        if not process.done():
            worker.stop_event.set()
            allow_shutdown.set()
            await asyncio.wait_for(process, timeout=2)
        event.remove(worker_engine.sync_engine, "before_cursor_execute", record_sql)
        await worker_engine.dispose()


@pytest.mark.asyncio
async def test_two_real_workers_execute_each_job_once(
    engine: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rag_platform.worker import runtime as runtime_module

    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="closing-two-workers")
    now = datetime.now(UTC)
    job_ids = [
        await insert_job(
            engine,
            tenant_id,
            "test.two-workers",
            f"two-worker-{index}",
            run_after=now - timedelta(seconds=1),
        )
        for index in range(4)
    ]
    processed: dict[uuid.UUID, int] = {}
    active_handlers = 0
    max_active_handlers = 0
    two_workers_running = asyncio.Event()
    all_completed = asyncio.Event()

    async def concurrent_handler(context: Any, payload: BaseModel) -> None:
        nonlocal active_handlers, max_active_handlers
        del payload
        processed[context.job_id] = processed.get(context.job_id, 0) + 1
        active_handlers += 1
        max_active_handlers = max(max_active_handlers, active_handlers)
        if active_handlers >= 2:
            two_workers_running.set()
        try:
            await two_workers_running.wait()
        finally:
            active_handlers -= 1

    registry = JobRegistry()
    registry.register(
        "test.two-workers",
        JobDefinition(_EmptyJobPayload, timeout_seconds=5, handler=concurrent_handler),
    )
    original_complete = cast(Any, runtime_module).complete
    completion_count = 0

    async def count_complete(*args: Any, **kwargs: Any) -> bool:
        nonlocal completion_count
        changed = await original_complete(*args, **kwargs)
        if changed:
            completion_count += 1
            if completion_count == len(job_ids):
                all_completed.set()
        return bool(changed)

    monkeypatch.setattr(cast(Any, runtime_module), "complete", count_complete)
    worker_settings = _worker_settings(test_database_url)
    worker_engines = [create_worker_engine(worker_settings) for _ in range(2)]
    workers = [
        WorkerRuntime(worker_settings, worker_engine, registry=registry)
        for worker_engine in worker_engines
    ]
    processes: list[asyncio.Task[None]] = []
    for worker in workers:
        start_listener = worker.start_listener

        async def ephemeral_listener(start: Any = start_listener) -> None:
            await start(host="127.0.0.1", port=0)

        monkeypatch.setattr(worker, "start_listener", ephemeral_listener)
        processes.append(asyncio.create_task(worker.run()))

    try:
        await asyncio.wait_for(all_completed.wait(), timeout=3)
        assert max_active_handlers == 2
        assert processed == {job_id: 1 for job_id in job_ids}
        for worker in workers:
            worker.stop_event.set()
            worker.wake_event.set()
        await asyncio.wait_for(asyncio.gather(*processes), timeout=3)
        async with tenant_transaction(engine, tenant_id) as connection:
            rows = (
                await connection.execute(
                    "SELECT id, status, attempts FROM jobs WHERE tenant_id=:tenant",
                    {"tenant": tenant_id},
                )
            ).all()
        assert {row[0] for row in rows} == set(job_ids)
        assert all(row[1:] == ("succeeded", 1) for row in rows)
    finally:
        for worker in workers:
            worker.stop_event.set()
            worker.wake_event.set()
        if processes:
            await asyncio.gather(*processes, return_exceptions=True)
        for worker_engine in worker_engines:
            await worker_engine.dispose()
        await delete_workspace(engine, tenant_id)


def test_tenant_table_guard_meta_test_detects_unprotected_table() -> None:
    assert tenant_table_violations([("unprotected_fixture", False, False, 0, True)]) == [
        "unprotected_fixture"
    ]


def test_tenant_root_guard_meta_test_detects_missing_force_rls() -> None:
    assert tenant_table_violations([("workspaces", True, False, 1, False)]) == ["workspaces"]


def test_identity_table_guard_meta_test_detects_unlisted_table() -> None:
    assert unclassified_unscoped_tables(["users", "future_unscoped_table"]) == [
        "future_unscoped_table"
    ]


@pytest.mark.asyncio
async def test_documents_are_forced_tenant_rls_and_demo_writes_are_rejected(
    engine: AsyncEngine,
) -> None:
    user_id = uuid.uuid4()
    own_tenant = uuid.uuid4()
    demo_tenant = uuid.uuid4()
    async with system_transaction(engine) as connection:
        await connection.execute(
            "INSERT INTO users(id,kind) VALUES (:id,'registered')", {"id": user_id}
        )
    async with tenant_transaction(engine, demo_tenant) as connection:
        await connection.execute(
            "INSERT INTO workspaces(id,kind,name) VALUES (:id,'demo','Demo workspace')",
            {"id": demo_tenant},
        )
    with pytest.raises(DBAPIError):
        async with tenant_transaction(engine, demo_tenant) as connection:
            await connection.execute(
                "INSERT INTO documents(tenant_id,title,created_by) "
                "VALUES (:tenant,'blocked.pdf',:user)",
                {"tenant": demo_tenant, "user": user_id},
            )

    async with tenant_transaction(engine, own_tenant) as connection:
        await connection.execute(
            "INSERT INTO workspaces(id,kind,name) VALUES (:id,'personal','Documents')",
            {"id": own_tenant},
        )
        document_id = (
            await connection.execute(
                "INSERT INTO documents(tenant_id,title,created_by) "
                "VALUES (:tenant,'good.pdf',:user) RETURNING id",
                {"tenant": own_tenant, "user": user_id},
            )
        ).scalar_one()
        version_id = (
            await connection.execute(
                """INSERT INTO document_versions(
                   tenant_id,document_id,version_number,size_bytes,sha256,storage_key)
               VALUES (:tenant,:document,1,8,:sha,:key) RETURNING id""",
                {
                    "tenant": own_tenant,
                    "document": document_id,
                    "sha": b"x" * 32,
                    "key": "blobs/" + uuid.uuid4().hex,
                },
            )
        ).scalar_one()
    async with system_transaction(engine) as connection:
        await connection.execute(
            "INSERT INTO stored_blobs(storage_key,version_id,size_bytes) VALUES (:key,:version,8)",
            {"key": "blobs/" + uuid.uuid4().hex, "version": version_id},
        )
        catalog = await connection.execute(
            """SELECT relrowsecurity,relforcerowsecurity FROM pg_class
               WHERE relname IN ('documents','document_versions') ORDER BY relname"""
        )
        assert catalog.all() == [(True, True), (True, True)]
        version_update = await connection.execute(
            "SELECT has_column_privilege('rag_app','stored_blobs','version_id','UPDATE')"
        )
        assert version_update.scalar_one()
        size_update = await connection.execute(
            "SELECT has_column_privilege('rag_app','stored_blobs','size_bytes','UPDATE')"
        )
        assert not size_update.scalar_one()


@pytest.mark.asyncio
async def test_worker_can_publish_only_within_its_tenant(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_a, user_a, name="index publish A")
    await create_workspace(engine, tenant_b, user_b, name="index publish B")

    records: list[tuple[uuid.UUID, uuid.UUID]] = []
    for tenant_id, user_id in ((tenant_a, user_a), (tenant_b, user_b)):
        async with tenant_transaction(engine, tenant_id, user_id) as connection:
            document_id = cast(
                uuid.UUID,
                (
                    await connection.execute(
                        "INSERT INTO documents(tenant_id,title,created_by) "
                        "VALUES (:tenant,'publish.pdf',:user) RETURNING id",
                        {"tenant": tenant_id, "user": user_id},
                    )
                ).scalar_one(),
            )
            version_id = cast(
                uuid.UUID,
                (
                    await connection.execute(
                        "INSERT INTO document_versions(tenant_id,document_id,version_number,"
                        "size_bytes,sha256,storage_key) VALUES (:tenant,:document,1,8,:sha,:key) "
                        "RETURNING id",
                        {
                            "tenant": tenant_id,
                            "document": document_id,
                            "sha": bytes([len(records) + 1]) * 32,
                            "key": "blobs/" + uuid.uuid4().hex,
                        },
                    )
                ).scalar_one(),
            )
            records.append((document_id, version_id))

    worker = _worker_engine(test_database_url)
    try:
        async with tenant_transaction(worker, tenant_a) as connection:
            version_update = await connection.execute(
                "UPDATE document_versions SET status='ready',embedding_model=:model,"
                "embedding_revision=:revision,embedding_dimension=384,collection_name=:collection,"
                "indexed_at=now(),updated_at=now() WHERE id=:version",
                {
                    "model": "BAAI/bge-small-en-v1.5",
                    "revision": "test-revision",
                    "collection": "chunks-bge-small-en-v1.5-s1",
                    "version": records[0][1],
                },
            )
            assert version_update.rowcount == 1
            document_update = await connection.execute(
                "UPDATE documents SET active_version_id=:version,updated_at=now() "
                "WHERE id=:document",
                {"version": records[0][1], "document": records[0][0]},
            )
            assert document_update.rowcount == 1
            cross_tenant_update = await connection.execute(
                "UPDATE documents SET active_version_id=:version WHERE id=:document",
                {"version": records[1][1], "document": records[1][0]},
            )
            assert cross_tenant_update.rowcount == 0

        async with tenant_transaction(engine, tenant_a) as connection:
            state = (
                await connection.execute(
                    "SELECT d.active_version_id,v.status,v.embedding_dimension "
                    "FROM documents d JOIN document_versions v ON v.id=d.active_version_id "
                    "WHERE d.id=:document",
                    {"document": records[0][0]},
                )
            ).one()
            assert state == (records[0][1], "ready", 384)
    finally:
        await worker.dispose()
        await delete_workspace(engine, tenant_a)
        await delete_workspace(engine, tenant_b)


@pytest.mark.asyncio
@pytest.mark.qdrant
async def test_publishing_crash_prefixes_resume_without_exposing_partial_version(
    engine: AsyncEngine,
    test_database_url: str,
) -> None:
    tenant_id, user_id, document_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="index-publish-crashes")
    worker = _worker_engine(test_database_url)
    key = os.environ.get("QDRANT_API_KEY")
    client = QdrantClient(
        url=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"),
        api_key=key,
        timeout=5,
    )
    settings = _worker_settings(test_database_url).model_copy(
        update={
            "qdrant_url": os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"),
            "qdrant_api_key": SecretStr(key) if key else None,
            "qdrant_collection_alias": f"test-active-{uuid.uuid4().hex}",
            "index_max_points": 100,
        }
    )
    embedder = FakeEmbedder()
    physical_collection = collection_name(embedder.model_name)
    context = JobContext(worker, uuid.uuid4(), tenant_id, 1, "publish-test")
    active_version: uuid.UUID | None = None

    async def insert_chunked(version_number: int) -> uuid.UUID:
        version_id = uuid.uuid4()
        if version_number == 1:
            async with tenant_transaction(engine, tenant_id, user_id) as connection:
                await connection.execute(
                    "INSERT INTO documents(id,tenant_id,title,created_by) "
                    "VALUES (:id,:tenant,'index-test.pdf',:user)",
                    {"id": document_id, "tenant": tenant_id, "user": user_id},
                )
        async with tenant_transaction(engine, tenant_id, user_id) as connection:
            await connection.execute(
                "INSERT INTO document_versions(id,tenant_id,document_id,version_number,size_bytes,"
                "sha256,storage_key) VALUES (:id,:tenant,:document,:number,1,:sha,:key)",
                {
                    "id": version_id,
                    "tenant": tenant_id,
                    "document": document_id,
                    "number": version_number,
                    "sha": bytes([version_number]) * 32,
                    "key": f"blobs/{uuid.uuid4().hex}",
                },
            )
        async with tenant_transaction(worker, tenant_id) as connection:
            await connection.execute(
                """UPDATE document_versions SET status='chunked',parser_name='docling',
                       parser_version='test',parser_profile='standard',chunker_version='test',
                       chunker_config='{}'::jsonb,page_count=1,chunk_count=1,processed_at=now()
                   WHERE id=:id""",
                {
                    "id": version_id,
                },
            )
            await connection.execute(
                """INSERT INTO chunks(
                       tenant_id,document_id,version_id,chunk_index,text,token_count,
                       page_start,page_end,section_path,kind)
                   VALUES (:tenant,:document,:version,0,:text,5,1,1,ARRAY['Intro'],'paragraph')""",
                {
                    "tenant": tenant_id,
                    "document": document_id,
                    "version": version_id,
                    "text": f"Intro\nindexable passage number {version_number}",
                },
            )
        return version_id

    try:
        for version_number, crash_after in enumerate(
            [
                None,
                "after_upsert",
                "after_count_verification",
                "after_searchable",
                "after_activation",
                "after_retirement",
            ],
            start=1,
        ):
            version_id = await insert_chunked(version_number)

            class CrashInjected(RuntimeError):
                pass

            def checkpoint(stage: str, target: str | None = crash_after) -> None:
                if stage == target:
                    raise CrashInjected(stage)

            if crash_after is not None:
                with pytest.raises(CrashInjected):
                    await publish_chunked_version(
                        context,
                        document_id=document_id,
                        version_id=version_id,
                        settings=settings,
                        client=client,
                        embedder=embedder,
                        checkpoint=checkpoint,
                    )
                async with tenant_transaction(engine, tenant_id) as connection:
                    pointer = (
                        await connection.execute(
                            "SELECT active_version_id FROM documents WHERE id=:document",
                            {"document": document_id},
                        )
                    ).scalar_one_or_none()
                    assert pointer == (
                        version_id
                        if crash_after in {"after_activation", "after_retirement"}
                        else active_version
                    )

            await publish_chunked_version(
                context,
                document_id=document_id,
                version_id=version_id,
                settings=settings,
                client=client,
                embedder=embedder,
            )
            async with tenant_transaction(engine, tenant_id) as connection:
                state = (
                    await connection.execute(
                        "SELECT d.active_version_id,v.status FROM documents d "
                        "JOIN document_versions v ON v.id=:version WHERE d.id=:document",
                        {"document": document_id, "version": version_id},
                    )
                ).one()
                assert state == (version_id, "ready")
            assert count_version(client, physical_collection, tenant_id, version_id) == 1
            if active_version is not None:
                assert count_version(client, physical_collection, tenant_id, active_version) == 0
            active_version = version_id

        class _Store:
            def __init__(self) -> None:
                self.deleted: list[str] = []

            async def delete(self, key: str) -> None:
                self.deleted.append(key)

        store = _Store()
        down_client = QdrantClient(url="http://127.0.0.1:1", timeout=1)
        delete_registry = JobRegistry()
        register_document_jobs(delete_registry, store, settings, down_client)  # type: ignore[arg-type]
        delete_definition = delete_registry.get("document.delete")
        assert delete_definition.handler is not None
        with pytest.raises(TransientJobError) as failure:
            await delete_definition.handler(context, DeleteDocumentPayload(document_id=document_id))
        assert failure.value.code == "index_unavailable"
        async with tenant_transaction(engine, tenant_id) as connection:
            assert (
                await connection.execute(
                    "SELECT id FROM documents WHERE id=:document", {"document": document_id}
                )
            ).one_or_none() is not None
        down_client.close()

        delete_registry = JobRegistry()
        register_document_jobs(delete_registry, store, settings, client)  # type: ignore[arg-type]
        delete_handler = delete_registry.get("document.delete").handler
        assert delete_handler is not None
        await delete_handler(context, DeleteDocumentPayload(document_id=document_id))
        assert len(store.deleted) == 6
        assert active_version is not None
        assert count_version(client, physical_collection, tenant_id, active_version) == 0
        async with tenant_transaction(engine, tenant_id) as connection:
            assert (
                await connection.execute(
                    "SELECT id FROM documents WHERE id=:document", {"document": document_id}
                )
            ).one_or_none() is None
    finally:
        if client.collection_exists(physical_collection):
            client.delete_collection(physical_collection)
        client.close()
        await worker.dispose()
        await delete_workspace(engine, tenant_id)


@pytest.mark.asyncio
@pytest.mark.qdrant
async def test_index_reconcile_grace_period_and_deletion_ceiling(engine: AsyncEngine) -> None:
    tenant_id, user_id, document_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await create_workspace(engine, tenant_id, user_id, name="index-reconcile")
    client = QdrantClient(
        url=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"),
        api_key=os.environ.get("QDRANT_API_KEY"),
        timeout=5,
    )
    name = collection_name(f"reconcile/{uuid.uuid4().hex}")
    failed_version, live_version = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    try:
        async with tenant_transaction(engine, tenant_id, user_id) as connection:
            await connection.execute(
                "INSERT INTO documents(id,tenant_id,title,created_by) "
                "VALUES (:id,:tenant,'reconcile-test.pdf',:user)",
                {"id": document_id, "tenant": tenant_id, "user": user_id},
            )
            for version_id, number, status, failure in (
                (failed_version, 1, "failed", "index_failed"),
                (live_version, 2, "pending", None),
            ):
                await connection.execute(
                    "INSERT INTO document_versions(id,tenant_id,document_id,version_number,status,"
                    "failure_code,size_bytes,sha256,storage_key) "
                    "VALUES (:id,:tenant,:document,:number,:status,:failure,1,:sha,:key)",
                    {
                        "id": version_id,
                        "tenant": tenant_id,
                        "document": document_id,
                        "number": number,
                        "status": status,
                        "failure": failure,
                        "sha": bytes([number]) * 32,
                        "key": f"blobs/{uuid.uuid4().hex}",
                    },
                )
        ensure_collection(client, name=name, alias=None, dimension=4)
        client.upsert(
            name,
            [
                models.PointStruct(
                    id=uuid.uuid4(),
                    vector={"dense": [1.0, 0.0, 0.0, 0.0]},
                    payload={
                        "tenant_id": str(tenant_id),
                        "document_id": str(document_id),
                        "version_id": str(failed_version),
                        "chunk_id": str(uuid.uuid4()),
                        "chunk_index": index,
                        "searchable": False,
                        "indexed_at": now.isoformat(),
                        "text": f"failed version passage {index}",
                    },
                )
                for index in range(2)
            ]
            + [
                models.PointStruct(
                    id=uuid.uuid4(),
                    vector={"dense": [0.0, 1.0, 0.0, 0.0]},
                    payload={
                        "tenant_id": str(tenant_id),
                        "document_id": str(document_id),
                        "version_id": str(live_version),
                        "chunk_id": str(uuid.uuid4()),
                        "chunk_index": 0,
                        "searchable": False,
                        "indexed_at": now.isoformat(),
                        "text": "live version passage",
                    },
                )
            ],
            wait=True,
        )
        before_grace = await reconcile_index(engine, client, name, now=now, grace_hours=24)
        assert before_grace["points_removed"] == 0
        assert count_version(client, name, tenant_id, failed_version) == 2
        client.set_payload(
            name,
            {"indexed_at": (now - timedelta(days=2)).isoformat()},
            points=tenant_filter(tenant_id, version_id=failed_version),
            wait=True,
        )
        ceiling = await reconcile_index(
            engine, client, name, now=now, grace_hours=24, deletion_ceiling=1
        )
        assert ceiling["report_only"] is True
        assert ceiling["ceiling_exceeded"] is True
        assert count_version(client, name, tenant_id, failed_version) == 2
        cleaned = await reconcile_index(engine, client, name, now=now, grace_hours=24)
        assert cleaned["points_removed"] == 2
        assert count_version(client, name, tenant_id, failed_version) == 0
        assert count_version(client, name, tenant_id, live_version) == 1
    finally:
        if client.collection_exists(name):
            client.delete_collection(name)
        client.close()
        await delete_workspace(engine, tenant_id)
