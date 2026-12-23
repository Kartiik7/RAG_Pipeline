import ipaddress

import pytest
from httpx import ASGITransport, AsyncClient

from rag_platform.core.config import Settings
from rag_platform.core.limiting import SlidingWindowLimiter, client_ip
from rag_platform.main import create_app


def test_sliding_window_limit_and_key_bound_with_fake_clock() -> None:
    now = [100.0]
    limiter = SlidingWindowLimiter(max_keys=2, clock=lambda: now[0])

    assert limiter.check("first", limit=1, window_seconds=10) is None
    assert limiter.check("first", limit=1, window_seconds=10) == 10.0
    limiter.check("second", limit=1, window_seconds=10)
    limiter.check("third", limit=1, window_seconds=10)
    assert len(limiter._events) == 2

    now[0] += 10.1
    assert limiter.check("third", limit=1, window_seconds=10) is None


def test_forwarded_ip_requires_trusted_peer_and_uses_rightmost_untrusted() -> None:
    trusted = (ipaddress.ip_network("10.0.0.0/8"),)
    scope = {
        "client": ("10.1.2.3", 1234),
        "headers": [(b"x-forwarded-for", b"198.51.100.1, 10.2.3.4, 203.0.113.5")],
    }
    assert client_ip(scope, trusted) == "203.0.113.5"
    scope["client"] = ("198.51.100.9", 1234)
    assert client_ip(scope, trusted) == "198.51.100.9"


@pytest.mark.asyncio
async def test_api_limit_returns_retry_after_and_exempts_liveness() -> None:
    app = create_app(Settings(environment="test", api_rate_limit_per_minute=1))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        first = await client.get("/api/missing")
        blocked = await client.get("/api/missing")
        live = await client.get("/api/livez")

    assert first.status_code == 404
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert int(blocked.headers["retry-after"]) >= 1
    assert live.status_code == 200
