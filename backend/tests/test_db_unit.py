import logging
from typing import Any, cast

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from rag_platform.core.database_logging import database_logger, log_database_failure
from rag_platform.core.request_context import JsonLogFormatter
from rag_platform.db.guards import (
    IDENTITY_EXCEPTION_TABLES,
    TENANT_ROOT_TABLES,
    cross_tenant_policy_tables,
    unclassified_unscoped_tables,
)
from rag_platform.db.transactions import _check_rls_role, tenant_transaction

pytestmark = pytest.mark.unit


def test_database_failure_log_contains_only_exception_classes_and_loop_hint(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FakeDriverError(Exception):
        pass

    driver_error = FakeDriverError(
        "ProactorEventLoop postgresql://fake-user:fake-password@db.invalid/app SELECT fake_secret"
    )
    error = DBAPIError(
        "SELECT fake_secret",
        {"password": "fake-password"},
        driver_error,
        False,
    )

    with caplog.at_level(logging.WARNING, logger=database_logger.name):
        log_database_failure(error)

    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    assert record.__dict__["exception_class"] == "DBAPIError"
    assert record.__dict__["driver_exception_class"] == "FakeDriverError"
    assert record.__dict__["hint"] == "windows_event_loop"
    logged_line = JsonLogFormatter().format(record)
    assert '"exception_class":"DBAPIError"' in logged_line
    assert '"driver_exception_class":"FakeDriverError"' in logged_line
    for private_value in (
        "postgresql://fake-user:fake-password@db.invalid/app",
        "fake-password",
        "SELECT fake_secret",
    ):
        assert private_value not in logged_line


def test_unscoped_guard_requires_an_explicit_identity_or_tenant_root_classification() -> None:
    assert unclassified_unscoped_tables([*IDENTITY_EXCEPTION_TABLES, *TENANT_ROOT_TABLES]) == []
    assert unclassified_unscoped_tables([*IDENTITY_EXCEPTION_TABLES, "future_table"]) == [
        "future_table"
    ]


def test_cross_tenant_worker_policy_guard_meta_test_detects_another_table() -> None:
    assert cross_tenant_policy_tables([("jobs", "true", "true")]) == {"jobs"}
    assert cross_tenant_policy_tables([("jobs", "true", "true"), ("workspaces", "true", None)]) == {
        "jobs",
        "workspaces",
    }


class _RoleResult:
    def __init__(self, bypasses_rls: bool) -> None:
        self._bypasses_rls = bypasses_rls

    def scalar_one(self) -> bool:
        return self._bypasses_rls


class _RoleConnection:
    def __init__(self, bypasses_rls: bool) -> None:
        self._bypasses_rls = bypasses_rls

    async def execute(self, statement: Any) -> _RoleResult:
        del statement
        return _RoleResult(self._bypasses_rls)


@pytest.mark.asyncio
async def test_role_guard_refuses_bypassrls_role() -> None:
    with pytest.raises(RuntimeError, match="must not be superuser or bypass"):
        await _check_rls_role(cast(AsyncConnection, _RoleConnection(True)))


@pytest.mark.asyncio
async def test_tenant_id_none_is_rejected_before_engine_access() -> None:
    with pytest.raises(ValueError, match="tenant_id must be a UUID"):
        async with tenant_transaction(cast(AsyncEngine, object()), cast(str, None)):
            pass
