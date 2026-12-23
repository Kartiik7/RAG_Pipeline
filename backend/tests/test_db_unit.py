from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from rag_platform.db.guards import (
    IDENTITY_EXCEPTION_TABLES,
    TENANT_ROOT_TABLES,
    unclassified_unscoped_tables,
)
from rag_platform.db.transactions import _check_rls_role, tenant_transaction

pytestmark = pytest.mark.unit


def test_unscoped_guard_requires_an_explicit_identity_or_tenant_root_classification() -> None:
    assert unclassified_unscoped_tables([*IDENTITY_EXCEPTION_TABLES, *TENANT_ROOT_TABLES]) == []
    assert unclassified_unscoped_tables([*IDENTITY_EXCEPTION_TABLES, "future_table"]) == [
        "future_table"
    ]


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
