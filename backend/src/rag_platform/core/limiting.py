import ipaddress
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from rag_platform.core.request_context import request_id_var


class SlidingWindowLimiter:
    """An in-process limiter with a fixed upper bound on key storage."""

    def __init__(
        self,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be positive.")
        self._max_keys = max_keys
        self._clock = clock
        self._events: dict[str, deque[float]] = {}
        self._last_seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def check(self, key: str, *, limit: int, window_seconds: int) -> float | None:
        if limit < 1 or window_seconds < 1:
            raise ValueError("Rate limit and window must be positive.")
        now = self._clock()
        with self._lock:
            events = self._events.get(key)
            if events is None:
                if len(self._events) >= self._max_keys:
                    oldest_key = min(self._last_seen, key=self._last_seen.__getitem__)
                    del self._events[oldest_key]
                    del self._last_seen[oldest_key]
                events = deque()
                self._events[key] = events
            boundary = now - window_seconds
            while events and events[0] <= boundary:
                events.popleft()
            self._last_seen[key] = now
            if len(events) >= limit:
                return max(0.0, events[0] + window_seconds - now)
            events.append(now)
            return None


def _ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
    networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(address.version == network.version and address in network for network in networks)


def client_ip(
    scope: Scope,
    trusted_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = (),
) -> str:
    peer = _ip(str((scope.get("client") or ("unknown", 0))[0]))
    if peer is None:
        return "unknown"
    if not trusted_networks or not _is_trusted(peer, trusted_networks):
        return peer.compressed
    forwarded: str | None = None
    for name, value in scope.get("headers", []):
        if name.lower() == b"x-forwarded-for":
            forwarded = value.decode("latin-1")
            break
    if forwarded is None:
        return peer.compressed
    addresses = [_ip(item) for item in forwarded.split(",")]
    for address in reversed(addresses):
        if address is not None and not _is_trusted(address, trusted_networks):
            return address.compressed
    return peer.compressed


class RateLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: SlidingWindowLimiter,
        limit: int,
        window_seconds: int = 60,
        trusted_networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network] = (),
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.limit = limit
        self.window_seconds = window_seconds
        self.trusted_networks = trusted_networks

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not (path == "/api" or path.startswith("/api/")) or path == "/api/livez":
            await self.app(scope, receive, send)
            return
        ip_address = client_ip(scope, self.trusted_networks)
        retry_after = self.limiter.check(
            f"api-ip:{ip_address}", limit=self.limit, window_seconds=self.window_seconds
        )
        if retry_after is None:
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {
                "error": {
                    "code": "rate_limited",
                    "message": "Too many requests. Try again shortly.",
                    "request_id": request_id_var.get(),
                }
            },
            status_code=429,
            headers={
                "Retry-After": str(max(1, int(retry_after + 0.999))),
                "Cache-Control": "no-store",
            },
        )
        await response(scope, receive, send)


def enforce_limit(
    limiter: SlidingWindowLimiter,
    key: str,
    *,
    limit: int,
    window_seconds: int = 60,
) -> None:
    retry_after = limiter.check(key, limit=limit, window_seconds=window_seconds)
    if retry_after is not None:
        from rag_platform.core.errors import ApiError

        raise ApiError(
            "rate_limited",
            "Too many requests. Try again shortly.",
            status_code=429,
            headers={"Retry-After": str(max(1, int(retry_after + 0.999)))},
        )
