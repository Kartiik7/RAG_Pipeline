from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.core.config import Settings
from rag_platform.core.errors import ApiError
from rag_platform.core.limiting import SlidingWindowLimiter, client_ip, enforce_limit
from rag_platform.db.transactions import system_transaction, tenant_transaction, user_transaction

Provider = Literal["google", "github"]
FLOW_COOKIE = "rag_oauth_flow"
SESSION_COOKIE = "rag_session"
FLOW_TTL = timedelta(minutes=10)


async def _json_response(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_bytes: int = 64 * 1024,
    **kwargs: Any,
) -> Any:
    async with client.stream(method, url, **kwargs) as response:
        response.raise_for_status()
        content = bytearray()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > max_bytes:
                raise ValueError("Provider response was too large.")
    try:
        return json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("Provider response was invalid.") from exc


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def _origin_ok(request: Request, settings: Settings) -> bool:
    origin = request.headers.get("origin")
    if origin:
        return origin.rstrip("/") == settings.public_base_url
    referer = request.headers.get("referer")
    if referer:
        return referer.startswith(settings.public_base_url + "/")
    return settings.environment == "local"


def _require_origin(request: Request, settings: Settings) -> None:
    if not _origin_ok(request, settings) or (
        "sec-fetch-site" in request.headers
        and request.headers["sec-fetch-site"] not in {"same-origin", "none"}
    ):
        raise ApiError("origin_rejected", "Request origin is not allowed.", status_code=403)


def _provider_settings(settings: Settings, provider: Provider) -> tuple[str, str]:
    if provider == "google":
        if not settings.google_client_id or not settings.google_client_secret:
            raise ApiError(
                "provider_unavailable", "This sign-in provider is unavailable.", status_code=404
            )
        return settings.google_client_id, settings.google_client_secret.get_secret_value()
    if not settings.github_client_id or not settings.github_client_secret:
        raise ApiError(
            "provider_unavailable", "This sign-in provider is unavailable.", status_code=404
        )
    return settings.github_client_id, settings.github_client_secret.get_secret_value()


async def _exchange_provider(
    provider: Provider,
    settings: Settings,
    code: str,
    verifier: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, str | None]:
    client_id, client_secret = _provider_settings(settings, provider)
    callback = f"{settings.public_base_url}/api/auth/{provider}/callback"
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(10.0), follow_redirects=False, transport=transport
    ) as client:
        if provider == "google":
            token_url = "https://oauth2.googleapis.com/token"
            profile_url = "https://openidconnect.googleapis.com/v1/userinfo"
            payload = {
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
                "redirect_uri": callback,
            }
        else:
            token_url = "https://github.com/login/oauth/access_token"
            profile_url = "https://api.github.com/user"
            payload = {
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": callback,
            }
        token_data = await _json_response(
            client, "POST", token_url, data=payload, headers={"Accept": "application/json"}
        )
        if not isinstance(token_data, dict):
            raise ValueError("Provider token response was invalid.")
        access_token = token_data.get("access_token")
        if not isinstance(access_token, str) or len(access_token) > 4096:
            raise ValueError("Provider token response was invalid.")
        profile = await _json_response(
            client,
            "GET",
            profile_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                **(
                    {"User-Agent": "rag-document-intelligence-platform"}
                    if provider == "github"
                    else {}
                ),
            },
        )
        if not isinstance(profile, dict):
            raise ValueError("Provider profile was invalid.")
    if provider == "google":
        subject, name = profile.get("sub"), profile.get("name")
        if not isinstance(subject, str) or (name is not None and not isinstance(name, str)):
            raise ValueError("Provider profile was invalid.")
    else:
        subject, name, login_name = profile.get("id"), profile.get("name"), profile.get("login")
        if (
            not isinstance(subject, int)
            or isinstance(subject, bool)
            or (name is not None and not isinstance(name, str))
            or not isinstance(login_name, str)
        ):
            raise ValueError("Provider profile was invalid.")
        name = name or login_name
    if not subject or len(str(subject)) > 255:
        raise ValueError("Provider profile was invalid.")
    clean_name = (
        "".join(char for char in name if not unicodedata.category(char).startswith("C"))
        if isinstance(name, str)
        else ""
    )
    clean_name = clean_name.strip()[:100]
    return str(subject), clean_name or None


def _session_response(
    request: Request, settings: Settings, data: dict[str, Any] | None
) -> JSONResponse:
    payload: dict[str, Any] = {"authenticated": data is not None}
    if data:
        payload["user"] = {"kind": data["kind"], "display_name": data["display_name"]}
        payload["workspace"] = {"kind": data["workspace_kind"], "name": data["workspace_name"]}
        payload["csrf_token"] = data["csrf_token"]
        payload["session_expires_at"] = data["expires_at"].isoformat()
    else:
        payload["providers"] = list(settings.enabled_providers)
        payload["guest_enabled"] = True
    response = JSONResponse(payload, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
    if data:
        response.headers["X-CSRF-Token"] = data["csrf_token"]
    return response


async def _load_session(
    engine: AsyncEngine, token: str | None, settings: Settings
) -> dict[str, Any] | None:
    if not token or len(token) != 43:
        return None
    async with system_transaction(engine) as conn:
        result = await conn.execute(
            """SELECT s.id AS session_id, s.user_id, s.csrf_token, s.expires_at, s.last_seen_at,
                      u.kind, u.display_name, u.expires_at AS user_expires
               FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = :token_hash AND s.expires_at > now()
                 AND (u.expires_at IS NULL OR u.expires_at > now())""",
            {"token_hash": _digest(token)},
        )
        row = result.mappings().first()
        if row is None:
            return None
        if row["kind"] == "registered" and row["last_seen_at"] < datetime.now(UTC) - timedelta(
            seconds=settings.registered_session_idle_seconds
        ):
            return None
        if (
            row["kind"] == "guest"
            and row["user_expires"] is not None
            and row["user_expires"] <= datetime.now(UTC)
        ):
            return None
        if row["kind"] == "registered":
            await conn.execute(
                "UPDATE sessions SET last_seen_at = now() WHERE id = :id "
                "AND last_seen_at < now() - make_interval(secs => :interval_seconds)",
                {
                    "id": row["session_id"],
                    "interval_seconds": settings.session_touch_interval_seconds,
                },
            )
    async with user_transaction(engine, row["user_id"]) as conn:
        result = await conn.execute(
            "SELECT w.id, w.kind, w.name FROM memberships m "
            "JOIN workspaces w ON w.id=m.tenant_id WHERE m.user_id=:user_id "
            "ORDER BY CASE w.kind WHEN 'personal' THEN 0 WHEN 'guest' THEN 1 ELSE 2 END LIMIT 1",
            {"user_id": row["user_id"]},
        )
        workspace = result.mappings().first()
    if workspace is None:
        return None
    return {
        **dict(row),
        "workspace_id": workspace["id"],
        "workspace_kind": workspace["kind"],
        "workspace_name": workspace["name"],
    }


async def _create_session(
    engine: AsyncEngine,
    settings: Settings,
    *,
    user_id: UUID,
    tenant_id: UUID,
    user_kind: str,
    guest_expiry: datetime | None = None,
) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    ttl = (
        settings.guest_session_absolute_seconds
        if user_kind == "guest"
        else settings.registered_session_absolute_seconds
    )
    expires = guest_expiry or datetime.now(UTC) + timedelta(seconds=ttl)
    async with tenant_transaction(engine, tenant_id, user_id) as conn:
        await conn.execute(
            "INSERT INTO sessions(user_id, token_hash, csrf_token, expires_at) "
            "VALUES (:user_id,:hash,:csrf,:expires)",
            {"user_id": user_id, "hash": _digest(token), "csrf": csrf, "expires": expires},
        )
    return token, csrf


def _cookie(
    response: Response, request: Request, settings: Settings, name: str, value: str, *, max_age: int
) -> None:
    del request
    secure = settings.environment != "local"
    cookie_name = f"__Host-{name}" if secure else name
    response.set_cookie(
        cookie_name,
        value,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def _cookie_name(settings: Settings, name: str) -> str:
    return f"__Host-{name}" if settings.environment != "local" else name


def create_auth_router(
    settings: Settings,
    engine: AsyncEngine | None,
    limiter: SlidingWindowLimiter,
    transport: httpx.AsyncBaseTransport | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["auth"])

    def require_engine() -> AsyncEngine:
        if engine is None:
            raise ApiError(
                "service_unavailable", "The service is temporarily unavailable.", status_code=503
            )
        return engine

    def auth_limit(request: Request) -> None:
        enforce_limit(
            limiter,
            f"auth-ip:{client_ip(request.scope, settings.trusted_proxy_networks)}",
            limit=settings.auth_rate_limit_per_minute,
        )

    @router.get("/session")
    async def get_session(request: Request) -> JSONResponse:
        auth_limit(request)
        token = request.cookies.get(_cookie_name(settings, SESSION_COOKIE))
        if not token:
            return _session_response(request, settings, None)
        data = await _load_session(
            require_engine(),
            token,
            settings,
        )
        return _session_response(request, settings, data)

    @router.post("/guest", status_code=201)
    async def create_guest(request: Request) -> JSONResponse:
        _require_origin(request, settings)
        auth_limit(request)
        db = require_engine()
        ip = client_ip(request.scope, settings.trusted_proxy_networks)
        enforce_limit(
            limiter,
            f"guest-hour:{ip}",
            limit=settings.guest_sessions_per_hour_per_ip,
            window_seconds=3600,
        )
        enforce_limit(
            limiter,
            f"guest-day:{ip}",
            limit=settings.guest_sessions_per_day_per_ip,
            window_seconds=86400,
        )
        now = datetime.now(UTC)
        expires = now + timedelta(seconds=settings.guest_session_absolute_seconds)
        user_id, tenant_id = uuid4(), uuid4()
        async with tenant_transaction(db, tenant_id, user_id) as conn:
            await conn.execute(
                "INSERT INTO users(id,kind,expires_at) VALUES (:u,'guest',:e)",
                {"u": user_id, "e": expires},
            )
            await conn.execute(
                "INSERT INTO workspaces(id,kind,name,expires_at) "
                "VALUES (:t,'guest','Guest workspace',:e)",
                {"t": tenant_id, "e": expires},
            )
            await conn.execute(
                "INSERT INTO memberships(tenant_id,user_id,role) VALUES (:t,:u,'owner')",
                {"t": tenant_id, "u": user_id},
            )
            result = await conn.execute(
                "INSERT INTO quota_usage(subject,quota_name,window_start,count) "
                "VALUES ('global','guest_sessions',:d,1) "
                "ON CONFLICT(subject,quota_name,window_start) DO UPDATE "
                "SET count=quota_usage.count+1 WHERE quota_usage.count < :limit RETURNING count",
                {"d": datetime.now(UTC).date(), "limit": settings.guest_sessions_global_per_day},
            )
            if result.scalar_one_or_none() is None:
                raise ApiError(
                    "guest_limit_reached",
                    "Guest access is temporarily unavailable.",
                    status_code=429,
                )
            session_token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            await conn.execute(
                "INSERT INTO sessions(user_id,token_hash,csrf_token,expires_at) "
                "VALUES (:u,:h,:c,:e)",
                {"u": user_id, "h": _digest(session_token), "c": csrf, "e": expires},
            )
        response = JSONResponse(
            {
                "authenticated": True,
                "user": {"kind": "guest", "display_name": None},
                "workspace": {"kind": "guest", "name": "Guest workspace"},
                "csrf_token": csrf,
                "session_expires_at": expires.isoformat(),
            },
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )
        _cookie(
            response,
            request,
            settings,
            SESSION_COOKIE,
            session_token,
            max_age=settings.guest_session_absolute_seconds,
        )
        return response

    @router.get("/{provider}/login")
    async def login(provider: Provider, request: Request) -> RedirectResponse:
        auth_limit(request)
        client_id, _ = _provider_settings(settings, provider)
        db = require_engine()
        browser, state = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        async with system_transaction(db) as conn:
            await conn.execute("DELETE FROM auth_flows WHERE expires_at <= now()")
            await conn.execute(
                "INSERT INTO auth_flows(browser_binding_hash,state_hash,code_verifier,provider,"
                "expires_at) "
                "VALUES (:b,:s,:v,:p,now()+interval '10 minutes')",
                {"b": _digest(browser), "s": _digest(state), "v": verifier, "p": provider},
            )
        if provider == "google":
            endpoint = "https://accounts.google.com/o/oauth2/v2/auth"
            params = {
                "client_id": client_id,
                "redirect_uri": f"{settings.public_base_url}/api/auth/google/callback",
                "response_type": "code",
                "scope": "openid profile",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        else:
            endpoint = "https://github.com/login/oauth/authorize"
            params = {
                "client_id": client_id,
                "redirect_uri": f"{settings.public_base_url}/api/auth/github/callback",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        response = RedirectResponse(
            f"{endpoint}?{urlencode(params)}",
            status_code=303,
            headers={"Cache-Control": "no-store"},
        )
        _cookie(
            response, request, settings, FLOW_COOKIE, browser, max_age=int(FLOW_TTL.total_seconds())
        )
        return response

    @router.get("/{provider}/callback")
    async def callback(
        provider: Provider,
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> Response:
        auth_limit(request)
        failure = RedirectResponse("/?auth_error=authentication_failed", status_code=303)
        failure.headers["Cache-Control"] = "no-store"
        if error or not code or not state or len(code) > 2048 or len(state) > 256:
            return failure
        browser = request.cookies.get(_cookie_name(settings, FLOW_COOKIE))
        if not browser:
            return failure
        async with system_transaction(require_engine()) as conn:
            result = await conn.execute(
                "DELETE FROM auth_flows WHERE browser_binding_hash=:b AND state_hash=:s "
                "AND provider=:p AND expires_at>now() "
                "RETURNING code_verifier",
                {"b": _digest(browser), "s": _digest(state), "p": provider},
            )
            flow = result.mappings().first()
        if not flow:
            return failure
        try:
            subject, display_name = await _exchange_provider(
                provider, settings, code, flow["code_verifier"], transport
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return failure
        db = require_engine()
        async with system_transaction(db) as conn:
            result = await conn.execute(
                "SELECT user_id FROM identities WHERE provider=:p AND subject=:s",
                {"p": provider, "s": subject},
            )
            existing = result.scalar_one_or_none()
        if existing is None:
            user_id, tenant_id = uuid4(), uuid4()
            try:
                async with tenant_transaction(db, tenant_id, user_id) as conn:
                    await conn.execute(
                        "INSERT INTO users(id,kind,display_name) VALUES (:u,'registered',:n)",
                        {"u": user_id, "n": display_name},
                    )
                    await conn.execute(
                        "INSERT INTO workspaces(id,kind,name) VALUES (:t,'personal',:n)",
                        {"t": tenant_id, "n": (display_name or "Personal")[:190] + " workspace"},
                    )
                    await conn.execute(
                        "INSERT INTO memberships(tenant_id,user_id,role) VALUES (:t,:u,'owner')",
                        {"t": tenant_id, "u": user_id},
                    )
                    await conn.execute(
                        "INSERT INTO identities(user_id,provider,subject) VALUES (:u,:p,:s)",
                        {"u": user_id, "p": provider, "s": subject},
                    )
            except Exception:
                async with system_transaction(db) as conn:
                    result = await conn.execute(
                        "SELECT user_id FROM identities WHERE provider=:p AND subject=:s",
                        {"p": provider, "s": subject},
                    )
                    existing = result.scalar_one_or_none()
                if existing is None:
                    raise
                user_id = existing
        else:
            user_id = existing
        async with user_transaction(db, user_id) as conn:
            result = await conn.execute(
                "SELECT tenant_id FROM memberships WHERE user_id=:u ORDER BY tenant_id LIMIT 1",
                {"u": user_id},
            )
            tenant_id = result.scalar_one()
        old_token = request.cookies.get(_cookie_name(settings, SESSION_COOKIE))
        if old_token:
            async with system_transaction(db) as conn:
                await conn.execute(
                    "DELETE FROM sessions WHERE token_hash=:hash", {"hash": _digest(old_token)}
                )
        session_token, csrf = await _create_session(
            db, settings, user_id=user_id, tenant_id=tenant_id, user_kind="registered"
        )
        response = RedirectResponse("/", status_code=303, headers={"Cache-Control": "no-store"})
        response.delete_cookie(_cookie_name(settings, FLOW_COOKIE), path="/")
        _cookie(
            response,
            request,
            settings,
            SESSION_COOKIE,
            session_token,
            max_age=settings.registered_session_absolute_seconds,
        )
        response.headers["X-CSRF-Token"] = csrf
        return response

    @router.post("/logout", status_code=204)
    async def logout(request: Request) -> Response:
        _require_origin(request, settings)
        auth_limit(request)
        token = request.cookies.get(_cookie_name(settings, SESSION_COOKIE))
        if token:
            principal = await _load_session(require_engine(), token, settings)
            supplied = request.headers.get("x-csrf-token", "")
            if principal is not None and not hmac.compare_digest(supplied, principal["csrf_token"]):
                raise ApiError("csrf_failed", "Request could not be verified.", status_code=403)
            async with system_transaction(require_engine()) as conn:
                await conn.execute(
                    "DELETE FROM sessions WHERE token_hash=:h", {"h": _digest(token)}
                )
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        response.delete_cookie(_cookie_name(settings, SESSION_COOKIE), path="/")
        return response

    return router
