import asyncio
import logging
import signal
import sys
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.core.config import WorkerSettings
from rag_platform.core.request_context import JsonLogFormatter
from rag_platform.jobs.enqueue import Job
from rag_platform.jobs.registry import (
    JobDefinition,
    JobRegistry,
    PermanentJobError,
    TransientJobError,
)
from rag_platform.worker import runtime
from rag_platform.worker.runtime import WorkerRuntime, _check_event_loop

pytestmark = pytest.mark.unit


def _formatted_log(message: str, *, level: int, extra: dict[str, Any] | None = None) -> str:
    record = logging.LogRecord("rag_platform.worker", level, __file__, 1, message, (), None)
    for key, value in (extra or {}).items():
        setattr(record, key, value)
    return JsonLogFormatter().format(record)


def _settings(**values: Any) -> WorkerSettings:
    return WorkerSettings(
        worker_database_url=SecretStr(
            "postgresql+psycopg://rag_worker:private-password@localhost/rag_platform"
        ),
        **values,
    )


def _job(job_type: str = "test.failure") -> Job:
    return Job(
        uuid4(),
        uuid4(),
        job_type,
        {"identifier": "private-payload"},
        1,
        3,
        datetime.now(UTC),
        "lease-owner",
        "request-id",
    )


def test_worker_settings_rejects_missing_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WORKER_DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="WORKER_DATABASE_URL is required"):
        WorkerSettings.model_validate({})


def test_worker_settings_rejects_insecure_nonlocal_database_url() -> None:
    with pytest.raises(ValueError, match="secure sslmode"):
        WorkerSettings(
            environment="production",
            qdrant_url="https://qdrant.example",
            qdrant_api_key=SecretStr("private-test-key"),
            worker_database_url=SecretStr("postgresql+psycopg://worker:secret@db/app"),
            qdrant_url="https://qdrant.example",
            qdrant_api_key=SecretStr("test-placeholder"),
        )


@pytest.mark.parametrize(
    "qdrant_url",
    [
        "ftp://qdrant.example",
        "http://user:password@qdrant.example:6333",
        "http://qdrant.example:6333/?token=secret",
    ],
)
def test_worker_settings_rejects_invalid_qdrant_url(qdrant_url: str) -> None:
    with pytest.raises(ValueError, match="QDRANT_URL"):
        _settings(qdrant_url=qdrant_url)


def test_worker_settings_requires_https_qdrant_outside_local_and_test() -> None:
    with pytest.raises(ValueError, match="QDRANT_URL must use HTTPS"):
        WorkerSettings(
            environment="production",
            worker_database_url=SecretStr(
                "postgresql+psycopg://rag_worker:private@db.example/app?sslmode=require"
            ),
            qdrant_url="http://qdrant.example:6333",
            qdrant_api_key=SecretStr("private-qdrant-key"),
            blob_store="oci",
            oci_s3_endpoint="https://objects.example",
            oci_s3_region="test-region-1",
            oci_s3_bucket="test-bucket",
            oci_s3_access_key=SecretStr("test-access-key"),
            oci_s3_secret_key=SecretStr("test-secret-key"),
        )


def test_worker_settings_rejects_nonpositive_embedding_batch() -> None:
    with pytest.raises(ValueError, match="Worker settings must be positive"):
        _settings(embedding_batch_size=0)


def test_worker_event_loop_factory_uses_selector_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rag_platform.worker import __main__ as entrypoint

    monkeypatch.setattr(sys, "platform", "win32")
    assert isinstance(entrypoint._event_loop_factory(), asyncio.SelectorEventLoop)


def test_proactor_guard_logs_fix_and_refuses_worker_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines: list[str] = []
    monkeypatch.setattr(runtime.logger, "error", lambda message, **kwargs: lines.append(message))
    with pytest.raises(RuntimeError, match="Windows event loop"):
        _check_event_loop(cast(AsyncEngine, object()), "ProactorEventLoop")
    assert len(lines) == 1
    assert "SelectorEventLoop" in lines[0]


def test_worker_configuration_error_log_contains_no_url_or_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rag_platform.worker import __main__ as entrypoint

    fake_url = "postgresql+invalid://rag_worker:closing-secret@db.invalid/rag"
    lines: list[str] = []
    monkeypatch.setenv("WORKER_DATABASE_URL", fake_url)
    monkeypatch.setattr(entrypoint, "configure_logging", lambda level: None)
    monkeypatch.setattr(entrypoint.logger, "error", lambda message, **kwargs: lines.append(message))
    assert entrypoint.main() == 2
    logged = "\n".join(lines)
    assert "worker_configuration_invalid" in logged
    assert fake_url not in logged
    assert "closing-secret" not in logged


@pytest.mark.asyncio
async def test_wake_listener_coalesces_signal_and_ignores_malformed_input() -> None:
    worker = WorkerRuntime(_settings(), cast(AsyncEngine, object()))
    await worker.start_listener(host="127.0.0.1", port=0)
    assert worker._server is not None
    port = cast(Any, worker._server).sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"WW")
        await writer.drain()
        await reader.read()
        writer.close()
        await writer.wait_closed()
        assert not worker.wake_event.is_set()

        for _ in range(4):
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"W")
            await writer.drain()
            writer.close()
            await writer.wait_closed()
        await asyncio.sleep(0)
        assert worker.wake_event.is_set()
        assert await worker._wait_for_activity(0) == "wake"
        assert not worker.wake_event.is_set()
    finally:
        worker._server.close()
        await worker._server.wait_closed()


@pytest.mark.asyncio
async def test_second_shutdown_signal_forces_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    registrations: dict[signal.Signals, Any] = {}

    def fake_signal(number: signal.Signals, handler: Any) -> Any:
        previous = registrations.get(number, signal.SIG_DFL)
        registrations[number] = handler
        return previous

    monkeypatch.setattr(cast(Any, runtime).signal, "signal", fake_signal)
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    restore = runtime.install_shutdown_handlers(loop, stop_event, platform="win32")
    handler = registrations[signal.SIGINT]
    handler(signal.SIGINT, None)
    await asyncio.sleep(0)
    assert stop_event.is_set()
    with pytest.raises(KeyboardInterrupt):
        handler(signal.SIGINT, None)
    restore()


@pytest.mark.asyncio
async def test_worker_logs_do_not_include_payload_or_exception_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def handler(context: Any, payload: Any) -> None:
        del context, payload
        raise RuntimeError("private-payload postgresql://worker:private-password SELECT secret")

    registry = JobRegistry()

    class Payload:
        @classmethod
        def model_validate(cls, value: Any) -> Any:
            return value

    registry.register("test.failure", JobDefinition(cast(Any, Payload), 1, handler=handler))

    async def retry(*args: Any, **kwargs: Any) -> bool:
        del args, kwargs
        return True

    monkeypatch.setattr(runtime, "schedule_retry", retry)
    worker = WorkerRuntime(_settings(), cast(AsyncEngine, object()), registry=registry)
    captured: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        runtime.logger,
        "warning",
        lambda message, **kwargs: captured.append((message, kwargs.get("extra", {}))),
    )
    await worker.execute(_job())
    lines = "\n".join(
        _formatted_log(message, level=logging.WARNING, extra=extra) for message, extra in captured
    )
    assert '"exception_class":"RuntimeError"' in lines
    for private in ("private-payload", "private-password", "SELECT secret", "postgresql://"):
        assert private not in lines


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raised", "expected_code"),
    [
        (PermanentJobError("invalid_payload"), "invalid_payload"),
        (TransientJobError("transient_error"), "transient_error"),
    ],
)
async def test_worker_failure_classes_use_only_fixed_error_codes(
    monkeypatch: pytest.MonkeyPatch,
    raised: Exception,
    expected_code: str,
) -> None:
    async def handler(context: Any, payload: Any) -> None:
        del context, payload
        raise raised

    class Payload:
        @classmethod
        def model_validate(cls, value: Any) -> Any:
            return value

    registry = JobRegistry()
    registry.register("test.failure", JobDefinition(cast(Any, Payload), 1, handler=handler))
    finalized: list[str] = []

    async def finalize(*args: Any, **kwargs: Any) -> bool:
        del kwargs
        finalized.append(cast(str, args[3]))
        return True

    monkeypatch.setattr(runtime, "fail_permanent", finalize)
    monkeypatch.setattr(runtime, "schedule_retry", finalize)
    worker = WorkerRuntime(_settings(), cast(AsyncEngine, object()), registry=registry)
    await worker.execute(_job())
    assert finalized == [expected_code]


@pytest.mark.asyncio
async def test_worker_timeout_schedules_fixed_timeout_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def handler(context: Any, payload: Any) -> None:
        del context, payload
        await asyncio.Event().wait()

    class Payload:
        @classmethod
        def model_validate(cls, value: Any) -> Any:
            return value

    registry = JobRegistry()
    registry.register("test.slow", JobDefinition(cast(Any, Payload), 0.001, handler=handler))
    job = _job("test.slow")
    scheduled: list[str] = []

    async def schedule(*args: Any, **kwargs: Any) -> bool:
        del kwargs
        scheduled.append(cast(str, args[3]))
        return True

    monkeypatch.setattr(runtime, "schedule_retry", schedule)
    worker = WorkerRuntime(_settings(), cast(AsyncEngine, object()), registry=registry)
    await worker.execute(job)
    assert scheduled == ["timeout"]


@pytest.mark.asyncio
async def test_purge_failure_does_not_stop_worker_and_logs_no_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failed_purge(*args: Any, **kwargs: Any) -> int:
        del args, kwargs
        raise RuntimeError("private-password postgresql://secret SELECT private-payload")

    monkeypatch.setattr(runtime, "purge_expired", failed_purge)
    worker = WorkerRuntime(_settings(), cast(AsyncEngine, object()))
    captured: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        runtime.logger,
        "warning",
        lambda message, **kwargs: captured.append((message, kwargs.get("extra", {}))),
    )
    await worker.maintain()
    assert captured
    message, extra = captured[0]
    line = _formatted_log(message, level=logging.WARNING, extra=extra)
    assert '"exception_class":"RuntimeError"' in line
    for private in ("private-password", "postgresql://", "SELECT private-payload"):
        assert private not in line


@pytest.mark.asyncio
async def test_worker_idle_wait_does_not_query_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_calls: list[str] = []
    now = datetime.now(UTC)
    settings = _settings(worker_sweep_seconds=3600, worker_maintenance_seconds=3600)

    class DummyEngine:
        async def dispose(self) -> None:
            return None

    worker = WorkerRuntime(settings, cast(AsyncEngine, DummyEngine()), clock=lambda: now)

    async def no_op(self: WorkerRuntime) -> None:
        del self

    async def recovery(*args: Any, **kwargs: Any) -> int:
        del args, kwargs
        database_calls.append("recovery")
        return 0

    async def purge(*args: Any, **kwargs: Any) -> int:
        del args, kwargs
        database_calls.append("purge")
        return 0

    async def claim(*args: Any, **kwargs: Any) -> None:
        del args, kwargs
        database_calls.append("claim")
        return None

    async def next_job(*args: Any, **kwargs: Any) -> None:
        del args, kwargs
        database_calls.append("next-wakeup")
        return None

    async def idle_wait(self: WorkerRuntime, timeout: float) -> str:
        nonlocal now
        del timeout
        now += timedelta(minutes=10)
        self.stop_event.set()
        return "stop"

    monkeypatch.setattr(WorkerRuntime, "verify_role", no_op)
    monkeypatch.setattr(WorkerRuntime, "start_listener", no_op)
    monkeypatch.setattr(WorkerRuntime, "_wait_for_activity", idle_wait)
    monkeypatch.setattr(runtime, "recover_expired_leases", recovery)
    monkeypatch.setattr(runtime, "purge_expired", purge)
    monkeypatch.setattr(runtime, "claim_next", claim)
    monkeypatch.setattr(runtime, "next_wakeup_time", next_job)
    monkeypatch.setattr(runtime, "install_shutdown_handlers", lambda *args: lambda: None)
    await worker.run()
    assert database_calls == ["recovery", "purge", "claim", "next-wakeup"]
