from __future__ import annotations

import pytest
from pydantic import ValidationError

from satori.shade_browser_agent import (
    InputRequest,
    NavigateRequest,
    _validate_onion_url,
    _chromium_stderr_tail,
    chromium_arguments,
)


def test_browser_navigation_accepts_only_v3_onion_http_urls():
    url = "http://" + "a" * 56 + ".onion/path?q=1"
    assert _validate_onion_url(url) == url
    assert _validate_onion_url("https://" + "b" * 56 + ".onion:443/").startswith("https://")


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/",
        "http://127.0.0.1/",
        "http://localhost/",
        "http://" + "a" * 16 + ".onion/",
        "http://" + "a" * 56 + ".onion:8080/",
        "http://user:pass@" + "a" * 56 + ".onion/",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ],
)
def test_browser_navigation_rejects_non_onion_or_unsafe_urls(url):
    with pytest.raises(ValueError):
        _validate_onion_url(url)


def test_navigate_request_validates_destination():
    request = NavigateRequest(url="http://" + "c" * 56 + ".onion/")
    assert request.url.endswith(".onion/")
    with pytest.raises(ValidationError):
        NavigateRequest(url="https://example.com/")


def test_browser_input_actions_require_their_coordinates_or_payload():
    with pytest.raises(ValidationError):
        InputRequest(kind="click")
    with pytest.raises(ValidationError):
        InputRequest(kind="text")
    with pytest.raises(ValidationError):
        InputRequest(kind="key")
    assert InputRequest(kind="click", x=20, y=40).kind == "click"
    assert InputRequest(kind="text", text="hello").text == "hello"
    assert InputRequest(kind="scroll", x=10, y=10, delta_y=500).delta_y == 500


def test_browser_input_rejects_extra_fields_and_unbounded_coordinates():
    with pytest.raises(ValidationError):
        InputRequest(kind="click", x=20, y=40, arbitrary="value")
    with pytest.raises(ValidationError):
        InputRequest(kind="click", x=20_000, y=40)


def test_browser_image_starts_the_agent_server_on_loopback():
    from pathlib import Path

    dockerfile = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "shade"
        / "browser"
        / "Dockerfile"
    ).read_text(encoding="utf-8")

    assert 'ENTRYPOINT ["uvicorn", "browser_agent:app"' in dockerfile
    assert '"--host", "127.0.0.1"' in dockerfile
    assert '"--port", "8765"' in dockerfile
    assert "python /opt/shade/browser_agent.py" not in dockerfile



def test_chromium_routes_remote_hosts_through_session_socks_guard():
    args = chromium_arguments("/usr/bin/chromium", "/home/shade/profile")
    assert "--proxy-server=socks5://shade-tor:9050" in args
    assert "--proxy-bypass-list=<-loopback>" in args
    assert "--no-sandbox" in args
    assert "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE shade-tor" in args
    assert args[-1] == "about:blank"



def test_chromium_startup_diagnostics_are_bounded_and_safe_for_empty_logs():
    import io

    assert _chromium_stderr_tail(io.BytesIO(b"")) == ""
    content = b"x" * 10000 + b"\nChromium failed to start"
    detail = _chromium_stderr_tail(io.BytesIO(content), limit=128)
    assert len(detail) <= 128
    assert detail.endswith("Chromium failed to start")



def test_ci_browser_container_matches_production_isolation():
    from pathlib import Path

    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
    ).read_text(encoding="utf-8")
    for setting in (
        "--read-only",
        "--init",
        "--cap-drop ALL",
        "--security-opt no-new-privileges:true",
        "--memory 1g",
        "--cpus 1",
        "--pids-limit 256",
    ):
        assert setting in workflow



@pytest.mark.asyncio
async def test_browser_agent_marks_success_and_error_responses_no_store():
    import httpx

    from satori.shade_browser_agent import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://shade.test") as client:
        response = await client.get("/health")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"



def test_browser_debug_websocket_requires_exact_local_devtools_origin():
    from satori.shade_browser_agent import _valid_debug_websocket

    assert _valid_debug_websocket(
        "ws://127.0.0.1:9222/devtools/page/abc", path_prefix="/devtools/page/"
    )
    for value in (
        "ws://127.0.0.2:9222/devtools/page/abc",
        "ws://example.com:9222/devtools/page/abc",
        "ws://127.0.0.1:9223/devtools/page/abc",
        "ws://user@127.0.0.1:9222/devtools/page/abc",
        "ws://127.0.0.1:9222/devtools/page/abc?token=secret",
        "not a websocket url",
        "ws://[invalid",
    ):
        assert not _valid_debug_websocket(value, path_prefix="/devtools/page/")


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "click", "x": 10, "y": 20, "text": "unexpected"},
        {"kind": "text", "text": "hello", "x": 10, "y": 20},
        {"kind": "key", "key": "Enter", "delta_y": 100},
        {"kind": "scroll", "x": 10, "y": 20, "key": "Escape"},
        {"kind": "key", "key": "Enter\\nTarget.createTarget"},
    ],
)
def test_browser_input_rejects_fields_outside_action_contract(payload):
    with pytest.raises(ValidationError):
        InputRequest(**payload)


def test_browser_input_accepts_supported_key_and_scroll_payloads():
    assert InputRequest(kind="key", key="ArrowDown").key == "ArrowDown"
    assert InputRequest(kind="scroll", x=20, y=30, delta_y=450).delta_y == 450



def test_ci_runs_shade_egress_smoke_without_writing_to_read_only_container():
    from pathlib import Path

    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
    ).read_text(encoding="utf-8")
    assert "docker exec -i shade-browser-ci python - < scripts/verify-shade-egress.py" in workflow
    assert "docker cp scripts/verify-shade-egress.py" not in workflow



def test_browser_debug_websocket_accepts_only_browser_endpoint_path():
    from satori.shade_browser_agent import _valid_debug_websocket

    assert _valid_debug_websocket(
        "ws://127.0.0.1:9222/devtools/browser/abc",
        path_prefix="/devtools/browser/",
    )
    assert not _valid_debug_websocket(
        "ws://127.0.0.1:9222/devtools/page/abc",
        path_prefix="/devtools/browser/",
    )


@pytest.mark.asyncio
async def test_close_tab_rejects_untrusted_browser_debug_endpoint(monkeypatch):
    import httpx
    import satori.shade_browser_agent as agent

    monkeypatch.setattr(agent, "_TOKEN", "a" * 64)

    async def target(_target_id):
        return {"id": "page-123", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/page-123"}

    async def version(_path):
        return {"webSocketDebuggerUrl": "ws://attacker.invalid:9222/devtools/browser/abc"}

    async def cdp(*_args, **_kwargs):
        raise AssertionError("untrusted DevTools endpoint must never be contacted")

    monkeypatch.setattr(agent, "_target", target)
    monkeypatch.setattr(agent, "_json", version)
    monkeypatch.setattr(agent, "_cdp", cdp)

    transport = httpx.ASGITransport(app=agent.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://shade.test") as client:
        response = await client.delete(
            "/internal/v1/browser/tabs/page-123",
            headers={"Authorization": "Bearer " + "a" * 64},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "browser control endpoint is invalid"



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("encoded", "expected_status"),
    [
        ("/9j/2Q==", 200),
        ("bm90LWEtanBlZw==", 502),
        ("%%%invalid%%%", 502),
        ("eHh4eP/Z", 502),
        ("/9j/eHh4eA==", 502),
    ],
)
async def test_browser_screenshot_rejects_invalid_jpeg_payloads(
    monkeypatch, encoded, expected_status
):
    import httpx
    import satori.shade_browser_agent as agent

    monkeypatch.setattr(agent, "_TOKEN", "a" * 64)

    async def target(_target_id):
        return {"id": "page-123", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/page-123"}

    async def cdp(*_args, **_kwargs):
        return {"data": encoded}

    monkeypatch.setattr(agent, "_target", target)
    monkeypatch.setattr(agent, "_cdp", cdp)
    transport = httpx.ASGITransport(app=agent.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://shade.test") as client:
        response = await client.get(
            "/internal/v1/browser/tabs/page-123/screenshot",
            headers={"Authorization": "Bearer " + "a" * 64},
        )

    assert response.status_code == expected_status
    if expected_status == 200:
        assert response.headers["content-type"] == "image/jpeg"



def test_browser_control_token_requires_private_owned_regular_file(tmp_path, monkeypatch):
    import satori.shade_browser_agent as agent

    token_file = tmp_path / "control.token"
    token_file.write_text("a" * 64, encoding="ascii")
    token_file.chmod(0o600)
    monkeypatch.setattr(agent, "_TOKEN_FILE", token_file)
    assert agent._read_token() == "a" * 64

    token_file.chmod(0o644)
    with pytest.raises(RuntimeError, match="permissions"):
        agent._read_token()

    token_file.chmod(0o600)
    token_file.write_text("not-a-token", encoding="ascii")
    with pytest.raises(RuntimeError, match="invalid"):
        agent._read_token()

    token_file.unlink()
    target = tmp_path / "target.token"
    target.write_text("a" * 64, encoding="ascii")
    target.chmod(0o600)
    token_file.symlink_to(target)
    with pytest.raises(RuntimeError, match="not regular"):
        agent._read_token()


@pytest.mark.asyncio
async def test_create_tab_refuses_to_exceed_page_limit(monkeypatch):
    import httpx
    import satori.shade_browser_agent as agent

    monkeypatch.setattr(agent, "_TOKEN", "a" * 64)

    async def json_response(path):
        if path == "/json/version":
            return {"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/browser-id"}
        return [{"id": f"page-{index}", "type": "page"} for index in range(12)]

    async def unexpected_cdp(*_args, **_kwargs):
        raise AssertionError("Chromium must not create a thirteenth page")

    monkeypatch.setattr(agent, "_json", json_response)
    monkeypatch.setattr(agent, "_cdp", unexpected_cdp)
    transport = httpx.ASGITransport(app=agent.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://shade.test") as client:
        response = await client.post(
            "/internal/v1/browser/tabs",
            headers={"Authorization": "Bearer " + "a" * 64},
        )

    assert response.status_code == 429
    assert response.json()["detail"] == "browser tab limit reached"


@pytest.mark.asyncio
async def test_browser_control_rejects_invalid_bearer_token(monkeypatch):
    import httpx
    import satori.shade_browser_agent as agent

    monkeypatch.setattr(agent, "_TOKEN", "a" * 64)
    transport = httpx.ASGITransport(app=agent.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://shade.test") as client:
        response = await client.get(
            "/internal/v1/browser/tabs",
            headers={"Authorization": "Bearer " + "b" * 64},
        )

    assert response.status_code == 401


def test_browser_control_token_waits_for_post_start_tmpfs_injection(tmp_path, monkeypatch):
    import satori.shade_browser_agent as agent

    token_file = tmp_path / "control.token"
    monkeypatch.setattr(agent, "_TOKEN_FILE", token_file)
    monkeypatch.setattr(agent, "_TOKEN_WAIT_SECONDS", 0.0)
    with pytest.raises(RuntimeError, match="unavailable"):
        agent._read_token()


def test_browser_control_token_waits_for_complete_archive_write(tmp_path, monkeypatch):
    import satori.shade_browser_agent as agent

    token_file = tmp_path / "control.token"
    token_file.write_text("a" * 12, encoding="ascii")
    token_file.chmod(0o600)
    monkeypatch.setattr(agent, "_TOKEN_FILE", token_file)
    monkeypatch.setattr(agent, "_TOKEN_WAIT_SECONDS", 1.0)
    slept = False

    def finish_upload(_seconds):
        nonlocal slept
        if not slept:
            token_file.write_text("b" * 64, encoding="ascii")
            token_file.chmod(0o600)
            slept = True

    monkeypatch.setattr(agent.time, "sleep", finish_upload)
    assert agent._read_token() == "b" * 64
