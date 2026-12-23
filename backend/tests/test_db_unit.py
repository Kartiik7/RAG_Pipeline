from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from rag_platform.db.transactions import _check_rls_role, tenant_transaction

pytestmark = pytest.mark.unit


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
