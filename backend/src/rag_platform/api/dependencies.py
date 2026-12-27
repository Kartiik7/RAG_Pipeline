from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.auth import SESSION_COOKIE, _cookie_name, _load_session
from rag_platform.core.config import Settings
from rag_platform.core.errors import ApiError
from rag_platform.core.limiting import SlidingWindowLimiter, enforce_limit
from rag_platform.db.transactions import system_transaction, tenant_transaction, user_transaction


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    session_id: UUID
    user_kind: str
    csrf_token: str
    workspace_id: UUID
    workspace_kind: str
    workspace_name: str


@dataclass(frozen=True)
class TenantContext:
    tenant_id: UUID
    user_id: UUID
    workspace_kind: str
    read_only: bool


async def get_principal(request: Request) -> Principal | None:
    settings: Settings = request.app.state.settings
    engine: AsyncEngine | None = request.app.state.engine
    if engine is None:
        raise ApiError(
            "service_unavailable", "The service is temporarily unavailable.", status_code=503
        )
    data = await _load_session(
        engine, request.cookies.get(_cookie_name(settings, SESSION_COOKIE)), settings
    )
    if data is None:
        return None
    return Principal(
        user_id=data["user_id"],
        session_id=data["session_id"],
        user_kind=data["kind"],
        csrf_token=data["csrf_token"],
        workspace_id=data["workspace_id"],
        workspace_kind=data["workspace_kind"],
        workspace_name=data["workspace_name"],
    )


async def require_principal(request: Request) -> Principal:
    principal = await get_principal(request)
    if principal is None:
        raise ApiError("unauthorized", "Sign-in is required.", status_code=401)
    return principal


async def require_csrf(request: Request) -> Principal:
    settings: Settings = request.app.state.settings
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    if origin:
        origin_ok = origin.rstrip("/") == settings.public_base_url
    elif referer:
        origin_ok = referer.startswith(settings.public_base_url + "/")
    else:
        origin_ok = settings.environment == "local"
    if not origin_ok or request.headers.get("sec-fetch-site", "same-origin") not in {
        "same-origin",
        "none",
    }:
        raise ApiError("csrf_failed", "Request could not be verified.", status_code=403)
    principal = await require_principal(request)
    import hmac

    if not hmac.compare_digest(request.headers.get("x-csrf-token", ""), principal.csrf_token):
        raise ApiError("csrf_failed", "Request could not be verified.", status_code=403)
    return principal


def session_rate_limit_dependency(
    limit: int = 120,
    window_seconds: int = 60,
) -> Callable[[Request], Awaitable[Principal]]:
    """Build a FastAPI dependency that applies a per-session sliding-window limit."""
    if limit < 1 or window_seconds < 1:
        raise ValueError("Rate limit and window must be positive.")

    async def check_session_limit(request: Request) -> Principal:
        principal = await require_principal(request)
        limiter: SlidingWindowLimiter = request.app.state.limiter
        enforce_limit(
            limiter,
            f"session:{principal.session_id}",
            limit=limit,
            window_seconds=window_seconds,
        )
        return principal

    return check_session_limit


async def resolve_tenant(
    principal: Principal,
    scope: Literal["own", "demo"],
    *,
    write: bool = False,
    engine: AsyncEngine,
) -> TenantContext:
    if scope == "own":
        return TenantContext(
            principal.workspace_id, principal.user_id, principal.workspace_kind, False
        )
    if write:
        raise ApiError("forbidden", "This workspace is read-only.", status_code=403)
    async with user_transaction(engine, principal.user_id) as conn:
        result = await conn.execute(
            "SELECT id FROM workspaces WHERE kind='demo' ORDER BY id LIMIT 1"
        )
        tenant_id = result.scalar_one_or_none()
    if tenant_id is None:
        raise ApiError(
            "service_unavailable", "The service is temporarily unavailable.", status_code=503
        )
    return TenantContext(tenant_id, principal.user_id, "demo", True)


async def consume_quota(
    engine: AsyncEngine,
    subject: str,
    name: str,
    limit: int,
    *,
    amount: int = 1,
    today: date | None = None,
) -> bool:
    if limit < 1 or amount < 1:
        raise ValueError("Quota limit and amount must be positive.")
    window = today or datetime.now(UTC).date()
    async with system_transaction(engine) as conn:
        result = await conn.execute(
            """INSERT INTO quota_usage(subject,quota_name,window_start,count)
               SELECT :subject,:name,:window,:amount WHERE :amount <= :limit
               ON CONFLICT(subject,quota_name,window_start) DO UPDATE
               SET count=quota_usage.count+:amount WHERE quota_usage.count+:amount <= :limit
               RETURNING count""",
            {"subject": subject, "name": name, "window": window, "limit": limit, "amount": amount},
        )
        return result.scalar_one_or_none() is not None


async def purge_expired(
    engine: AsyncEngine,
    now: datetime | None = None,
    batch_size: int = 100,
) -> int:
    if batch_size < 1:
        raise ValueError("Batch size must be positive.")
    instant = now or datetime.now(UTC)
    async with system_transaction(engine) as conn:
        await conn.execute("DELETE FROM sessions WHERE expires_at <= :now", {"now": instant})
        await conn.execute("DELETE FROM auth_flows WHERE expires_at <= :now", {"now": instant})
        await conn.execute(
            "DELETE FROM quota_usage WHERE window_start < :cutoff",
            {"cutoff": instant.date() - timedelta(days=7)},
        )
        result = await conn.execute(
            "SELECT id FROM users WHERE kind='guest' AND expires_at <= :now "
            "ORDER BY expires_at LIMIT :batch",
            {"now": instant, "batch": batch_size},
        )
        guest_ids = list(result.scalars())
    removed = 0
    for user_id in guest_ids:
        async with user_transaction(engine, user_id) as conn:
            result = await conn.execute(
                "SELECT tenant_id FROM memberships WHERE user_id=:u", {"u": user_id}
            )
            tenant_ids = list(result.scalars())
        for tenant_id in tenant_ids:
            async with tenant_transaction(engine, tenant_id, user_id) as conn:
                await conn.execute("DELETE FROM workspaces WHERE id=:t", {"t": tenant_id})
        async with system_transaction(engine) as conn:
            await conn.execute(
                "DELETE FROM users WHERE id=:u AND kind='guest' AND expires_at <= :now",
                {"u": user_id, "now": instant},
            )
        removed += 1
    return removed
