"""Authenticated, disposable Chromium control agent for one Shade session."""
from __future__ import annotations

import asyncio
import errno
import base64
import json
import os
import re
import subprocess
import time
from stat import S_ISREG
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
import websockets
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from websockets.exceptions import WebSocketException

_DEBUG = "http://127.0.0.1:9222"
_TOKEN_FILE = Path(os.getenv("SHADE_BROWSER_CONTROL_TOKEN_FILE", "/run/shade/control.token"))
_TOKEN = ""
_TOKEN_WAIT_SECONDS = 10.0
_BROWSER: asyncio.subprocess.Process | None = None
_TARGET_LOCK = asyncio.Lock()
_ONION = re.compile(r"^[a-z2-7]{56}\.onion$", re.ASCII)


def _read_token() -> str:
    """Read the injected token from tmpfs, allowing Docker start then archive upload."""
    deadline = time.monotonic() + _TOKEN_WAIT_SECONDS
    while True:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(_TOKEN_FILE, flags)
            with os.fdopen(descriptor, "rb", closefd=True) as token_file:
                metadata = os.fstat(token_file.fileno())
                if not S_ISREG(metadata.st_mode):
                    raise RuntimeError("Shade browser control token file is not regular")
                if metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
                    raise RuntimeError("Shade browser control token permissions are invalid")
                if metadata.st_size != 64:
                    if metadata.st_size > 64 or time.monotonic() >= deadline:
                        raise RuntimeError("Shade browser control token is invalid")
                    time.sleep(0.05)
                    continue
                raw = token_file.read(66)
        except RuntimeError:
            raise
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise RuntimeError("Shade browser control token file is not regular") from exc
            if exc.errno != errno.ENOENT or time.monotonic() >= deadline:
                raise RuntimeError("Shade browser control token is unavailable") from exc
            time.sleep(0.05)
            continue
        try:
            token = raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise RuntimeError("Shade browser control token is invalid") from exc
        if not re.fullmatch(r"[0-9a-f]{64}", token):
            raise RuntimeError("Shade browser control token is invalid")
        return token

def _validate_onion_url(value: str) -> str:
    if not isinstance(value, str) or len(value) > 4096:
        raise ValueError("navigation URL is invalid")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("only HTTP(S) v3 onion URLs are allowed")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL credentials are not allowed")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("navigation port is invalid") from exc
    if port not in {None, 80, 443}:
        raise ValueError("only onion ports 80 and 443 are allowed")
    host = parsed.hostname.lower().rstrip(".")
    if not _ONION.fullmatch(host):
        raise ValueError("only v3 onion destinations are allowed")
    return value


def _valid_debug_websocket(value: object, *, path_prefix: str) -> bool:
    """Accept only the local Chromium DevTools endpoint, never a remote socket."""
    if not isinstance(value, str) or len(value) > 2048:
        return False
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "ws"
            and parsed.hostname == "127.0.0.1"
            and parsed.port == 9222
            and parsed.username is None
            and parsed.password is None
            and parsed.path.startswith(path_prefix)
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


def chromium_arguments(chromium: str, profile: str) -> list[str]:
    """Build Chromium flags with all remote navigation forced through Shade Tor."""
    return [
        chromium,
        "--headless=new",
        "--remote-debugging-address=127.0.0.1",
        "--remote-debugging-port=9222",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-extensions",
        "--disable-translate",
        "--disable-features=WebRtcHideLocalIpsWithMdns,WebRTC",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--proxy-server=socks5://shade-tor:9050",
        "--proxy-bypass-list=<-loopback>",
        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE shade-tor",
        # Docker already supplies the outer per-session isolation boundary;
        # Chromium user namespaces are unavailable on standard hosted CI runners.
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--no-zygote",
        "--disable-dev-shm-usage",
        "--window-size=1280,800",
        "about:blank",
    ]


async def _json(path: str) -> object:
    async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
        response = await client.get(_DEBUG + path)
        response.raise_for_status()
        return response.json()


async def _target(target_id: str) -> dict:
    if not re.fullmatch(r"[0-9A-Fa-f-]{8,64}", target_id):
        raise HTTPException(404, "browser tab not found")
    rows = await _json("/json/list")
    if not isinstance(rows, list):
        raise HTTPException(503, "browser target inventory is unavailable")
    for row in rows:
        if (
            isinstance(row, dict)
            and row.get("id") == target_id
            and row.get("type") == "page"
        ):
            ws_url = row.get("webSocketDebuggerUrl")
            if not _valid_debug_websocket(ws_url, path_prefix="/devtools/page/"):
                raise HTTPException(503, "browser debugging endpoint is invalid")
            return row
    raise HTTPException(404, "browser tab not found")


async def _cdp(ws_url: str, method: str, params: dict | None = None) -> dict:
    try:
        async with websockets.connect(
            ws_url, open_timeout=4, close_timeout=1, max_size=6 * 1024 * 1024,
            ping_interval=20, ping_timeout=10,
        ) as socket:
            await socket.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
            while True:
                message = json.loads(await asyncio.wait_for(socket.recv(), timeout=10))
                if not isinstance(message, dict):
                    raise HTTPException(502, "Chromium returned an invalid control message")
                if message.get("id") != 1:
                    continue
                if "error" in message:
                    raise HTTPException(502, "Chromium rejected the browser operation")
                result = message.get("result", {})
                return result if isinstance(result, dict) else {}
    except HTTPException:
        raise
    except (OSError, TimeoutError, ValueError, WebSocketException) as exc:
        raise HTTPException(503, "Chromium control channel is unavailable") from exc


def _authorize(request: Request) -> None:
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "browser control authentication required")
    supplied = authorization[7:]
    import hmac

    if not hmac.compare_digest(supplied, _TOKEN):
        raise HTTPException(401, "browser control authentication failed")


class NavigateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str = Field(min_length=1, max_length=4096)

    @model_validator(mode="after")
    def validate_url(self):
        _validate_onion_url(self.url)
        return self


class InputRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["click", "text", "key", "scroll"]
    x: float | None = Field(default=None, ge=0, le=10000)
    y: float | None = Field(default=None, ge=0, le=10000)
    text: str | None = Field(default=None, max_length=4096)
    key: str | None = Field(
        default=None, min_length=1, max_length=32,
        pattern=r"^[A-Za-z0-9 _+.-]{1,32}$",
    )
    delta_x: float = Field(default=0, ge=-5000, le=5000)
    delta_y: float = Field(default=0, ge=-5000, le=5000)

    @model_validator(mode="after")
    def validate_action(self):
        has_coordinates = self.x is not None and self.y is not None
        if self.kind == "click":
            if not has_coordinates:
                raise ValueError("click requires x and y")
            if self.text is not None or self.key is not None or self.delta_x or self.delta_y:
                raise ValueError("click accepts coordinates only")
        elif self.kind == "text":
            if self.text is None:
                raise ValueError("text input requires text")
            if has_coordinates or self.key is not None or self.delta_x or self.delta_y:
                raise ValueError("text input accepts text only")
        elif self.kind == "key":
            if self.key is None:
                raise ValueError("key input requires key")
            if has_coordinates or self.text is not None or self.delta_x or self.delta_y:
                raise ValueError("key input accepts a key only")
        elif self.kind == "scroll":
            if not has_coordinates:
                raise ValueError("scroll requires x and y")
            if self.text is not None or self.key is not None:
                raise ValueError("scroll accepts coordinates and deltas only")
        return self


def _chromium_stderr_tail(stream, *, limit: int = 8192) -> str:
    """Return a bounded startup diagnostic without retaining browser history."""
    try:
        stream.flush()
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(max(0, size - limit))
        raw = stream.read(limit)
    except (OSError, ValueError):
        return ""
    return raw.decode("utf-8", "replace").strip()[-limit:]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _TOKEN, _BROWSER
    _TOKEN = _read_token()
    profile = "/home/shade/profile"
    Path(profile).mkdir(mode=0o700, parents=True, exist_ok=True)
    chromium = os.getenv("SHADE_CHROMIUM_PATH", "/usr/bin/chromium")
    args = chromium_arguments(chromium, profile)
    stderr_file = tempfile.TemporaryFile(mode="w+b")
    try:
        _BROWSER = await asyncio.create_subprocess_exec(
            *args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=stderr_file,
        )
        try:
            for _ in range(60):
                if _BROWSER.returncode is not None:
                    detail = _chromium_stderr_tail(stderr_file)
                    suffix = f": {detail}" if detail else ""
                    raise RuntimeError(f"Chromium exited during startup{suffix}")
                try:
                    await _json("/json/version")
                    break
                except (httpx.HTTPError, ValueError):
                    await asyncio.sleep(0.5)
            else:
                detail = _chromium_stderr_tail(stderr_file)
                suffix = f": {detail}" if detail else ""
                raise RuntimeError(f"Chromium readiness timed out{suffix}")
            version = await _json("/json/version")
            browser_ws = version.get("webSocketDebuggerUrl") if isinstance(version, dict) else None
            if not _valid_debug_websocket(
                browser_ws, path_prefix="/devtools/browser/"
            ):
                raise RuntimeError("Chromium control endpoint is invalid")
            await _cdp(browser_ws, "Browser.setDownloadBehavior", {"behavior": "deny"})
            yield
        finally:
            if _BROWSER and _BROWSER.returncode is None:
                _BROWSER.terminate()
                try:
                    await asyncio.wait_for(_BROWSER.wait(), timeout=5)
                except TimeoutError:
                    _BROWSER.kill()
                    await _BROWSER.wait()
            _BROWSER = None
            _TOKEN = ""
    finally:
        stderr_file.close()


app = FastAPI(title="Satori Shade Browser Agent", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.middleware("http")
async def no_store_browser_responses(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


@app.get("/health")
async def health():
    if _BROWSER is None or _BROWSER.returncode is not None:
        raise HTTPException(503, "browser process is unavailable")
    try:
        version = await _json("/json/version")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "browser process is unavailable") from None
    return {"status": "ready", "browser": isinstance(version, dict)}


@app.get("/internal/v1/browser/tabs", dependencies=[Depends(_authorize)])
async def list_tabs():
    rows = await _json("/json/list")
    if not isinstance(rows, list):
        raise HTTPException(503, "browser tab inventory is unavailable")
    return {
        "tabs": [
            {"id": row["id"], "title": str(row.get("title", ""))[:512],
             "url": str(row.get("url", ""))[:4096]}
            for row in rows
            if isinstance(row, dict) and row.get("type") == "page"
            and isinstance(row.get("id"), str)
        ]
    }


@app.post("/internal/v1/browser/tabs", dependencies=[Depends(_authorize)])
async def create_tab():
    version = await _json("/json/version")
    ws_url = version.get("webSocketDebuggerUrl") if isinstance(version, dict) else None
    if not _valid_debug_websocket(ws_url, path_prefix="/devtools/browser/"):
        raise HTTPException(503, "browser control endpoint is invalid")
    async with _TARGET_LOCK:
        rows = await _json("/json/list")
        if not isinstance(rows, list):
            raise HTTPException(503, "browser tab inventory is unavailable")
        page_count = sum(
            1 for row in rows if isinstance(row, dict) and row.get("type") == "page"
        )
        if page_count >= 12:
            raise HTTPException(429, "browser tab limit reached")
        result = await _cdp(ws_url, "Target.createTarget", {"url": "about:blank"})
    return {"id": result.get("targetId")}


@app.post("/internal/v1/browser/tabs/{target_id}/navigate",
          dependencies=[Depends(_authorize)])
async def navigate(target_id: str, body: NavigateRequest):
    target = await _target(target_id)
    await _cdp(target["webSocketDebuggerUrl"], "Page.enable")
    result = await _cdp(
        target["webSocketDebuggerUrl"], "Page.navigate", {"url": body.url}
    )
    return {"accepted": True, "error_text": result.get("errorText")}


@app.get("/internal/v1/browser/tabs/{target_id}/screenshot",
         dependencies=[Depends(_authorize)])
async def screenshot(target_id: str):
    target = await _target(target_id)
    await _cdp(target["webSocketDebuggerUrl"], "Page.enable")
    result = await _cdp(
        target["webSocketDebuggerUrl"], "Page.captureScreenshot",
        {"format": "jpeg", "quality": 70, "captureBeyondViewport": False},
    )
    encoded = result.get("data")
    if not isinstance(encoded, str) or len(encoded) > 5_600_000:
        raise HTTPException(502, "browser screenshot is unavailable")
    try:
        image = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise HTTPException(502, "browser screenshot is invalid") from exc
    if len(image) > 4 * 1024 * 1024:
        raise HTTPException(413, "browser screenshot exceeds the size limit")
    if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
        raise HTTPException(502, "browser screenshot is not a valid JPEG")
    return Response(content=image, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


@app.post("/internal/v1/browser/tabs/{target_id}/input",
          dependencies=[Depends(_authorize)])
async def send_input(target_id: str, body: InputRequest):
    target = await _target(target_id)
    ws = target["webSocketDebuggerUrl"]
    if body.kind == "click":
        await _cdp(ws, "Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": body.x, "y": body.y, "button": "left",
            "clickCount": 1,
        })
        await _cdp(ws, "Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": body.x, "y": body.y, "button": "left",
            "clickCount": 1,
        })
    elif body.kind == "text":
        await _cdp(ws, "Input.insertText", {"text": body.text})
    elif body.kind == "key":
        await _cdp(ws, "Input.dispatchKeyEvent", {
            "type": "keyDown", "key": body.key,
        })
        await _cdp(ws, "Input.dispatchKeyEvent", {
            "type": "keyUp", "key": body.key,
        })
    else:
        await _cdp(ws, "Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": body.x, "y": body.y,
            "deltaX": body.delta_x, "deltaY": body.delta_y,
        })
    return {"accepted": True}


@app.delete("/internal/v1/browser/tabs/{target_id}", dependencies=[Depends(_authorize)])
async def close_tab(target_id: str):
    target = await _target(target_id)
    version = await _json("/json/version")
    ws_url = version.get("webSocketDebuggerUrl") if isinstance(version, dict) else None
    if not _valid_debug_websocket(ws_url, path_prefix="/devtools/browser/"):
        raise HTTPException(503, "browser control endpoint is invalid")
    result = await _cdp(ws_url, "Target.closeTarget", {"targetId": target["id"]})
    return {"closed": bool(result.get("success"))}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
