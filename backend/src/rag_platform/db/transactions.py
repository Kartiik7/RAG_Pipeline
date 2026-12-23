import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID
from weakref import WeakKeyDictionary

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


class TenantConnection:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def execute(self, statement: str, parameters: dict[str, Any] | None = None) -> Any:
        return await self._connection.execute(text(statement), parameters or {})


class UserConnection:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def execute(self, statement: str, parameters: dict[str, Any] | None = None) -> Any:
        return await self._connection.execute(text(statement), parameters or {})


class SystemConnection:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def execute(self, statement: str, parameters: dict[str, Any] | None = None) -> Any:
        return await self._connection.execute(text(statement), parameters or {})


async def _check_rls_role(connection: AsyncConnection) -> None:
    result = await connection.execute(
        text(
            "SELECT r.rolsuper OR r.rolbypassrls FROM pg_roles AS r WHERE r.rolname = current_user"
        )
    )
    if result.scalar_one():
        raise RuntimeError("Database role must not be superuser or bypass row-level security.")


_guard_locks: WeakKeyDictionary[AsyncEngine, asyncio.Lock] = WeakKeyDictionary()
_guarded_engines: WeakKeyDictionary[AsyncEngine, bool] = WeakKeyDictionary()


async def _check_rls_role_once(engine: AsyncEngine, connection: AsyncConnection) -> None:
    lock = _guard_locks.setdefault(engine, asyncio.Lock())
    async with lock:
        if not _guarded_engines.get(engine, False):
            await _check_rls_role(connection)
            _guarded_engines[engine] = True


def _uuid(value: UUID | str, name: str) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


@asynccontextmanager
async def tenant_transaction(
    engine: AsyncEngine,
    tenant_id: UUID | str,
    user_id: UUID | str | None = None,
) -> AsyncIterator[TenantConnection]:
    tenant = _uuid(tenant_id, "tenant_id")
    user = _uuid(user_id, "user_id") if user_id is not None else None
    async with engine.begin() as connection:
        await _check_rls_role_once(engine, connection)
        await connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
            {"tenant_id": str(tenant)},
        )
        if user is not None:
            await connection.execute(
                text("SELECT set_config('app.user_id', :user_id, true)"),
                {"user_id": str(user)},
            )
        yield TenantConnection(connection)


@asynccontextmanager
async def user_transaction(
    engine: AsyncEngine,
    user_id: UUID | str,
) -> AsyncIterator[UserConnection]:
    user = _uuid(user_id, "user_id")
    async with engine.begin() as connection:
        await _check_rls_role_once(engine, connection)
        await connection.execute(
            text("SELECT set_config('app.user_id', :user_id, true)"),
            {"user_id": str(user)},
        )
        yield UserConnection(connection)


@asynccontextmanager
async def system_transaction(
    engine: AsyncEngine,
) -> AsyncIterator[SystemConnection]:
    async with engine.begin() as connection:
        yield SystemConnection(connection)
