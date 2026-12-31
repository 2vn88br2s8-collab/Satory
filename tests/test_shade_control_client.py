import json

import httpx
import pytest

from satori.shade_control_client import ShadeControlClient, ShadeControlClientError


def make_transport(calls, *, status=201, payload=None):
    def handler(request):
        calls.append(request)
        body = payload or {"capability": "opaque-" + "x" * 40, "expires_at": 1900.0}
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_control_client_create_uses_bearer_and_validated_no_store_response():
    calls = []
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=make_transport(calls),
    )
    try:
        session = await client.create()
        assert session.capability == "opaque-" + "x" * 40
        assert session.expires_at == 1900.0
        assert calls[0].method == "POST"
        assert calls[0].url.path == "/sessions"
        assert calls[0].headers["authorization"] == "Bearer " + "s" * 48
        assert not calls[0].url.query
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_control_client_sends_identity_capability_in_body_not_url():
    calls = []
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=make_transport(calls, status=200),
    )
    old = "old-capability-" + "x" * 32
    try:
        await client.replace_identity(old)
        assert calls[0].url.path == "/sessions/identity"
        assert old not in str(calls[0].url)
        assert calls[0].read().decode() == '{"capability":"' + old + '"}'
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_control_client_revoke_uses_body_and_no_redirects():
    calls = []
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=make_transport(calls, status=204),
    )
    token = "capability-" + "x" * 32
    try:
        await client.revoke(token)
        assert calls[0].method == "DELETE"
        assert calls[0].url.path == "/sessions"
        assert token not in str(calls[0].url)
        assert calls[0].read().decode() == '{"capability":"' + token + '"}'
        assert client._client.follow_redirects is False
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "url",
    [
        "http://shade-control.internal",
        "https://user:pass@shade-control.internal",
        "https://shade-control.internal?token=secret",
        "https://shade-control.internal/#fragment",
    ],
)
def test_control_client_rejects_unsafe_controller_urls(url):
    with pytest.raises(ValueError):
        ShadeControlClient(url, "s" * 48)


def test_control_client_allows_local_http_only_for_development():
    client = ShadeControlClient("http://127.0.0.1:8081", "s" * 48)
    assert client._client.base_url.scheme == "http"
    import asyncio
    asyncio.run(client.aclose())


def test_control_client_requires_strong_secret():
    with pytest.raises(ValueError):
        ShadeControlClient("https://shade-control.internal", "short")


@pytest.mark.asyncio
async def test_control_client_rejects_redirects_and_invalid_payloads():
    def redirect(_request):
        return httpx.Response(307, headers={"Location": "https://attacker.example"})
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=httpx.MockTransport(redirect),
    )
    try:
        with pytest.raises(ShadeControlClientError):
            await client.create()
    finally:
        await client.aclose()

    def malformed(_request):
        return httpx.Response(201, json={"capability": "tiny", "expires_at": 1900})
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=httpx.MockTransport(malformed),
    )
    try:
        with pytest.raises(ShadeControlClientError):
            await client.create()
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_control_client_readiness_probe_uses_health_endpoint():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"status": "ready"})

    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert await client.ping() is True
        assert calls[0].method == "GET"
        assert calls[0].url.path == "/health/ready"
        assert "authorization" not in calls[0].headers
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_control_client_readiness_fails_closed_on_unhealthy_controller():
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(503, json={"detail": "not ready"})
        ),
    )
    try:
        with pytest.raises(ShadeControlClientError):
            await client.ping()
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_control_client_preserves_unauthorized_status_for_invalid_capability():
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(410, json={"detail": "expired"})
        ),
    )
    try:
        with pytest.raises(ShadeControlClientError) as error:
            await client.replace_identity("invalid-" + "x" * 32)
        assert error.value.status_code == 410
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_control_client_forwards_browser_operations_with_capability_in_body():
    calls = []
    token = "browser-capability-" + "x" * 32
    target = "abcdef12-3456"

    def handler(request):
        calls.append(request)
        if request.url.path == "/browser/screenshot":
            return httpx.Response(
                200,
                content=b"jpeg-bytes",
                headers={"Content-Type": "image/jpeg"},
            )
        responses = {
            "/browser/tabs": {"tabs": []},
            "/browser/tabs/create": {"id": target},
            "/browser/navigate": {"accepted": True},
            "/browser/input": {"accepted": True},
            "/browser/tabs/close": {"closed": True},
        }
        return httpx.Response(200, json=responses[request.url.path])

    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert await client.browser_tabs(token) == {"tabs": []}
        assert await client.browser_create_tab(token) == {"id": target}
        assert await client.browser_navigate(
            token, target, "http://" + "a" * 56 + ".onion"
        ) == {"accepted": True}
        assert await client.browser_screenshot(token, target) == b"jpeg-bytes"
        assert await client.browser_input(
            token, target, {"kind": "scroll", "x": 640, "y": 400}
        ) == {"accepted": True}
        assert await client.browser_close_tab(token, target) == {"closed": True}
        assert [call.url.path for call in calls] == [
            "/browser/tabs",
            "/browser/tabs/create",
            "/browser/navigate",
            "/browser/screenshot",
            "/browser/input",
            "/browser/tabs/close",
        ]
        for call in calls:
            assert token not in str(call.url)
            assert call.headers["authorization"] == "Bearer " + "s" * 48
            assert json.loads(call.read().decode())["capability"] == token
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_control_client_preserves_expired_browser_session_status():
    client = ShadeControlClient(
        "https://shade-control.internal",
        "s" * 48,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(410, json={"detail": "expired"})
        ),
    )
    try:
        with pytest.raises(ShadeControlClientError) as error:
            await client.browser_tabs("browser-capability-" + "x" * 32)
        assert error.value.status_code == 410
    finally:
        await client.aclose()


def test_control_client_rejects_unpaired_mtls_identity():
    with pytest.raises(ValueError, match="must be paired"):
        ShadeControlClient(
            "https://shade-control.internal",
            "s" * 48,
            client_cert_file="/run/cert/client.crt",
        )
