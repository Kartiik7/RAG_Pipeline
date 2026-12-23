from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from rag_platform.api.auth import Provider, _exchange_provider
from rag_platform.core.config import Settings


@pytest.mark.parametrize(
    ("provider", "token_url", "profile_url", "profile"),
    [
        (
            "google",
            "https://oauth2.googleapis.com/token",
            "https://openidconnect.googleapis.com/v1/userinfo",
            {"sub": "google-subject", "name": "  Alice\u0000 Smith  "},
        ),
        (
            "github",
            "https://github.com/login/oauth/access_token",
            "https://api.github.com/user",
            {"id": 42, "login": "alice", "name": "  Alice\u0000 Smith  "},
        ),
    ],
)
@pytest.mark.asyncio
async def test_provider_exchange_uses_pkce_tls_endpoints_and_sanitizes_name(
    provider: Provider,
    token_url: str,
    profile_url: str,
    profile: dict[str, object],
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if str(request.url) == token_url:
            return httpx.Response(200, json={"access_token": "never-return-this"})
        return httpx.Response(200, json=profile)

    settings = Settings(
        environment="test",
        public_base_url="https://app.example",
        google_client_id="google-id",
        google_client_secret=SecretStr("google-secret"),
        github_client_id="github-id",
        github_client_secret=SecretStr("github-secret"),
    )
    transport = httpx.MockTransport(handler)
    subject, display_name = await _exchange_provider(
        provider, settings, "authorization-code", "a" * 64, transport
    )

    token_fields = parse_qs(requests[0].content.decode())
    assert str(requests[0].url) == token_url
    assert token_fields["code_verifier"] == ["a" * 64]
    assert token_fields["code"] == ["authorization-code"]
    assert token_fields["redirect_uri"] == [f"https://app.example/api/auth/{provider}/callback"]
    assert str(requests[1].url) == profile_url
    assert requests[1].headers["authorization"] == "Bearer never-return-this"
    assert subject == ("google-subject" if provider == "google" else "42")
    assert display_name == "Alice Smith"


@pytest.mark.asyncio
async def test_provider_exchange_rejects_oversized_response() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (64 * 1024 + 1))

    settings = Settings(
        environment="test",
        github_client_id="github-id",
        github_client_secret=SecretStr("github-secret"),
    )
    with pytest.raises(ValueError, match="too large"):
        await _exchange_provider(
            "github", settings, "code", "verifier", httpx.MockTransport(handler)
        )


@pytest.mark.parametrize("failure", ["http", "timeout", "malformed", "profile_oversize"])
@pytest.mark.asyncio
async def test_provider_exchange_fails_closed_for_provider_failures(failure: str) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if failure == "timeout":
            raise httpx.ReadTimeout("private timeout detail")
        if failure == "http":
            return httpx.Response(503, text="private-provider-error")
        if calls == 1:
            return httpx.Response(200, json={"access_token": "provider-token"})
        if failure == "malformed":
            return httpx.Response(200, content=b"not-json")
        return httpx.Response(200, content=b"x" * (64 * 1024 + 1))

    settings = Settings(
        environment="test",
        github_client_id="github-id",
        github_client_secret=SecretStr("github-secret"),
    )
    with pytest.raises((httpx.HTTPError, ValueError)):
        await _exchange_provider(
            "github", settings, "code", "verifier", httpx.MockTransport(handler)
        )
