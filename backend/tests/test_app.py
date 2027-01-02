import json
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, Field, SecretStr, ValidationError
from starlette.types import Message, Scope

import rag_platform.main as main_module
from rag_platform.core.config import Environment, Settings
from rag_platform.core.request_context import RequestContextMiddleware
from rag_platform.main import create_app


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=create_app(Settings(environment="test")))
    async with AsyncClient(transport=transport, base_url="http://testserver") as test_client:
        yield test_client


def test_settings_load_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    monkeypatch.setenv("APP_VERSION", "1.2.3")

    settings = Settings()

    assert settings.environment == "test"
    assert settings.log_level == "WARNING"
    assert settings.app_version == "1.2.3"


@pytest.mark.parametrize(
    ("field", "value"),
    [("environment", "invalid"), ("log_level", "TRACE")],
)
def test_invalid_settings_fail_validation(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({field: value})


def test_database_settings_require_url_and_mask_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(environment="local")

    settings = Settings(
        environment="local",
        database_url=SecretStr("postgresql+psycopg://private:secret@localhost/db"),
    )
    assert "private" not in repr(settings)
    assert "postgresql+psycopg" not in repr(settings)


def test_production_database_requires_secure_sslmode() -> None:
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            database_url=SecretStr("postgresql+psycopg://user:pass@db.example/app?sslmode=disable"),
        )


def test_auth_settings_validate_provider_and_public_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    for name in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GITHUB_CLIENT_ID",
        "GITHUB_CLIENT_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(environment="test")
    assert settings.public_base_url == "http://localhost:8000"
    assert settings.enabled_providers == ()
    assert settings.registered_session_absolute_seconds == 14 * 24 * 60 * 60
    assert settings.registered_session_idle_seconds == 3 * 24 * 60 * 60
    assert settings.guest_session_absolute_seconds == 24 * 60 * 60

    configured = Settings(
        environment="production",
        database_url=SecretStr("postgresql+psycopg://user:pass@db.example/app?sslmode=require"),
        public_base_url="https://app.example/",
        qdrant_url="https://qdrant.example",
        qdrant_api_key=SecretStr("test-qdrant-key"),
        google_client_id="google-client",
        google_client_secret=SecretStr("test-provider-secret"),
        trusted_proxy_cidrs="10.0.0.0/8, 2001:db8::/32",
        blob_store="oci",
        oci_s3_endpoint="https://namespace.compat.objectstorage.ap-singapore-1.oraclecloud.com",
        oci_s3_region="ap-singapore-1",
        oci_s3_bucket="test-bucket",
        oci_s3_access_key=SecretStr("test-access"),
        oci_s3_secret_key=SecretStr("test-secret"),
    )
    assert configured.public_base_url == "https://app.example"
    assert configured.enabled_providers == ("google",)
    assert len(configured.trusted_proxy_networks) == 2


@pytest.mark.parametrize("origin", ["https://app.example/path", "https://app.example?x=1"])
def test_public_base_url_rejects_non_origin(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(environment="local", public_base_url=origin)


@pytest.mark.asyncio
async def test_liveness_returns_version_and_fresh_server_request_ids() -> None:
    app = create_app(Settings(environment="test", app_version="1.2.3"))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        first = await client.get("/api/livez", headers={"X-Request-ID": "client-value"})
        second = await client.get("/api/livez")

    first_request_id = first.headers["x-request-id"]
    second_request_id = second.headers["x-request-id"]
    uuid.UUID(hex=first_request_id)
    uuid.UUID(hex=second_request_id)

    assert first.status_code == 200
    assert first.json() == {"status": "ok", "version": "1.2.3"}
    assert first_request_id != "client-value"
    assert first_request_id != second_request_id


@pytest.mark.asyncio
async def test_readiness_without_database_is_generic_and_liveness_stays_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    transport = ASGITransport(app=create_app(Settings(environment="test")))
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        ready = await client.get("/api/readyz")
        live = await client.get("/api/livez")

    assert ready.status_code == 503
    assert ready.json() == {"status": "unavailable", "checks": {"postgres": "down"}}
    assert live.status_code == 200


@pytest.mark.asyncio
async def test_startup_logs_windows_event_loop_fix_when_database_is_configured(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        main_module,
        "_running_loop_class_name",
        lambda: "ProactorEventLoop",
    )
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr("postgresql+psycopg://user:pass@localhost/app"),
        )
    )

    async with app.router.lifespan_context(app):
        pass

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    errors = [
        record
        for record in records
        if record["logger"] == "rag_platform.database" and record["level"] == "ERROR"
    ]
    assert len(errors) == 1
    assert "--loop asyncio:SelectorEventLoop" in errors[0]["message"]


@pytest.mark.asyncio
async def test_session_without_cookie_is_anonymous_even_when_database_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GITHUB_CLIENT_ID",
        "GITHUB_CLIENT_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    async with AsyncClient(
        transport=ASGITransport(app=create_app(Settings(environment="test"))),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/api/auth/session")

    assert response.status_code == 200
    assert response.json() == {
        "authenticated": False,
        "providers": [],
        "guest_enabled": True,
    }
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_auth_disabled_provider_is_generic_and_uncacheable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GITHUB_CLIENT_ID",
        "GITHUB_CLIENT_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    async with AsyncClient(
        transport=ASGITransport(app=create_app(Settings(environment="test"))),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/api/auth/google/login")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "provider_unavailable"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_guest_creation_rejects_foreign_origin_before_database_access() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(Settings(environment="test"))),
        base_url="http://testserver",
    ) as client:
        response = await client.post("/api/auth/guest", headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_rejected"


@pytest.mark.asyncio
async def test_guest_creation_rejects_cross_site_fetch_before_database_access() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=create_app(Settings(environment="test"))),
        base_url="http://localhost:8000",
    ) as client:
        response = await client.post(
            "/api/auth/guest",
            headers={"Origin": "http://localhost:8000", "Sec-Fetch-Site": "cross-site"},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_rejected"


@pytest.mark.asyncio
async def test_unsafe_request_without_origin_or_referer_is_rejected_outside_local() -> None:
    settings = Settings(
        environment="test",
        public_base_url="https://app.example",
    )
    async with AsyncClient(
        transport=ASGITransport(app=create_app(settings)), base_url="https://app.example"
    ) as client:
        response = await client.post("/api/auth/guest")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_rejected"


@pytest.mark.asyncio
async def test_oauth_callback_database_failure_redirects_service_unavailable() -> None:
    settings = Settings(
        environment="local",
        database_url=SecretStr(
            "postgresql+psycopg://unavailable:unavailable@127.0.0.1:1/unavailable?connect_timeout=1"
        ),
        google_client_id="test-client",
        google_client_secret=SecretStr("test-secret"),
    )
    app = create_app(settings)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://localhost:8000",
    ) as client:
        client.cookies.set("rag_oauth_flow", "B" * 43)
        response = await client.get(
            "/api/auth/google/callback",
            params={"code": "test-code", "state": "valid-state-value"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/?auth_error=service_unavailable"


@pytest.mark.parametrize(
    ("method", "path", "status_code", "error_code"),
    [
        ("GET", "/api/missing", 404, "not_found"),
        ("POST", "/api/livez", 405, "method_not_allowed"),
    ],
)
@pytest.mark.asyncio
async def test_http_errors_use_error_envelope(
    client: AsyncClient,
    method: str,
    path: str,
    status_code: int,
    error_code: str,
) -> None:
    response = await client.request(method, path)

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == error_code
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


@pytest.mark.asyncio
async def test_validation_error_lists_safe_field_details() -> None:
    app = create_app(Settings(environment="test"))

    class Payload(BaseModel):
        value: str = Field(strict=True)

    @app.post("/api/test-validation")
    async def validate_payload(payload: Payload) -> dict[str, str]:
        return {"value": payload.value}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post("/api/test-validation", json={"value": 987654321})

    body = response.text
    error = response.json()["error"]
    assert response.status_code == 422
    assert error["code"] == "validation_error"
    assert error["request_id"] == response.headers["x-request-id"]
    assert error["details"] == [{"location": ["body", "value"], "reason": "Expected a string."}]
    assert "987654321" not in body


@pytest.mark.asyncio
async def test_unhandled_exception_is_generic_response_with_stack_trace_in_logs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app(Settings(environment="test"))

    @app.get("/api/test-failure")
    async def fail() -> None:
        raise RuntimeError("private exception detail")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/test-failure")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert response.json()["error"]["message"] == "An internal error occurred."
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    assert "private exception detail" not in response.text

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    exception_record = next(
        record for record in records if record["logger"] == "rag_platform.errors"
    )
    assert exception_record["request_id"] == response.headers["x-request-id"]
    assert "RuntimeError: private exception detail" in exception_record["exception"]


@pytest.mark.asyncio
async def test_access_logs_are_json_and_omit_query_and_header_values(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app(Settings(environment="test"))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/api/livez?query-secret=not-for-logs",
            headers={"X-Private-Header": "header-secret"},
        )

    output = capsys.readouterr().out
    records = [json.loads(line) for line in output.splitlines() if line]
    access_record = next(record for record in records if record["logger"] == "rag_platform.access")

    assert access_record["request_id"] == response.headers["x-request-id"]
    assert access_record["extra"]["method"] == "GET"
    assert access_record["extra"]["route"] == "/api/livez"
    assert access_record["extra"]["status_code"] == 200
    assert "duration_ms" in access_record["extra"]
    assert "query-secret" not in output
    assert "not-for-logs" not in output
    assert "header-secret" not in output


@pytest.mark.parametrize("environment", ["local", "test"])
@pytest.mark.asyncio
async def test_interactive_docs_are_available_outside_production(environment: Environment) -> None:
    app = create_app(
        Settings(
            environment=environment,
            database_url=SecretStr("postgresql+psycopg://user:pass@localhost/db"),
        )
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/api/docs")).status_code == 200
        assert (await client.get("/api/openapi.json")).status_code == 200


@pytest.mark.asyncio
async def test_production_disables_docs_and_openapi() -> None:
    transport = ASGITransport(
        app=create_app(
            Settings(
                environment="production",
                database_url=SecretStr(
                    "postgresql+psycopg://user:pass@localhost/db?sslmode=require"
                ),
                public_base_url="https://app.example",
                qdrant_url="https://qdrant.example",
                qdrant_api_key=SecretStr("test-qdrant-key"),
                google_client_id="google-client",
                google_client_secret=SecretStr("test-provider-secret"),
                blob_store="oci",
                oci_s3_endpoint="https://namespace.compat.objectstorage.ap-singapore-1.oraclecloud.com",
                oci_s3_region="ap-singapore-1",
                oci_s3_bucket="test-bucket",
                oci_s3_access_key=SecretStr("test-access"),
                oci_s3_secret_key=SecretStr("test-secret"),
            )
        )
    )
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404


@pytest.mark.asyncio
async def test_request_middleware_preserves_streaming_chunks() -> None:
    test_app = FastAPI()

    @test_app.get("/stream")
    async def stream() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            yield b"first"
            yield b"second"

        return StreamingResponse(chunks())

    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/stream",
        "raw_path": b"/stream",
        "query_string": b"private=value",
        "root_path": "",
        "headers": [],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    sent: list[Message] = []
    request_sent = False

    async def receive() -> Message:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    middleware = RequestContextMiddleware(test_app)
    await middleware(scope, receive, send)

    body_chunks = [
        message["body"]
        for message in sent
        if message["type"] == "http.response.body" and message.get("body")
    ]
    assert body_chunks == [b"first", b"second"]
    response_start = next(message for message in sent if message["type"] == "http.response.start")
    assert any(header[0] == b"x-request-id" for header in response_start["headers"])
