"""Anonymous Shade session endpoints backed by the private runtime controller."""
from __future__ import annotations

from typing import Protocol
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError

from satori.shade_control_client import ShadeControlClientError
from satori.shadow_redis import RedisShadowSessionBroker, ShadowSessionError

COOKIE_NAME = "satori_shade"
LEGACY_COOKIE_NAME = "satory_shade"
COOKIE_PATH = "/api/v1/shade"
SESSION_TTL_SECONDS = 900


class _ControlledSession(Protocol):
    capability: str
    expires_at: float


class _ShadeControllerClient(Protocol):
    async def create(self) -> _ControlledSession: ...
    async def replace_identity(self, capability: str) -> _ControlledSession: ...
    async def revoke(self, capability: str) -> None: ...
    async def browser_tabs(self, capability: str) -> dict: ...
    async def browser_create_tab(self, capability: str) -> dict: ...
    async def browser_navigate(self, capability: str, target_id: str, url: str) -> dict: ...
    async def browser_screenshot(self, capability: str, target_id: str) -> bytes: ...
    async def browser_input(self, capability: str, target_id: str, action: dict) -> dict: ...
    async def browser_close_tab(self, capability: str, target_id: str) -> dict: ...


class BrowserTabRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: str = Field(min_length=8, max_length=64)


class BrowserNavigateRequest(BrowserTabRequest):
    url: str = Field(min_length=1, max_length=4096)


class BrowserInputRequest(BrowserTabRequest):
    action: dict


def _origin_allowed(request: Request, allowed_origins: set[str]) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return False
    normalized = f"{parsed.scheme}://{parsed.netloc}"
    if allowed_origins:
        return normalized in allowed_origins
    base = urlsplit(str(request.base_url))
    return normalized == f"{base.scheme}://{base.netloc}"


def create_shade_router(
    broker: RedisShadowSessionBroker,
    controller: _ShadeControllerClient,
    *,
    allowed_origins: set[str] | None = None,
    secure_cookie: bool = True,
) -> APIRouter:
    """Create cookie-only routes; all lifecycle mutations use private control plane."""
    router = APIRouter(prefix="/api/v1/shade", tags=["shade"])
    origins = allowed_origins or set()

    def require_same_origin(request: Request) -> None:
        if not _origin_allowed(request, origins):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Shade session request origin is not allowed",
                headers={"Cache-Control": "no-store"},
            )

    def set_capability_cookie(response: Response, capability: str) -> None:
        response.set_cookie(
            key=COOKIE_NAME,
            value=capability,
            max_age=SESSION_TTL_SECONDS,
            path=COOKIE_PATH,
            secure=secure_cookie,
            httponly=True,
            samesite="strict",
        )
        response.delete_cookie(
            LEGACY_COOKIE_NAME,
            path=COOKIE_PATH,
            secure=secure_cookie,
            httponly=True,
            samesite="strict",
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"

    def clear_capability_cookie(response: Response) -> None:
        for name in (COOKIE_NAME, LEGACY_COOKIE_NAME):
            response.delete_cookie(
                name,
                path=COOKIE_PATH,
                secure=secure_cookie,
                httponly=True,
                samesite="strict",
            )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"

    def read_capability(request: Request) -> tuple[str | None, bool]:
        current = request.cookies.get(COOKIE_NAME)
        if current:
            return current, False
        legacy = request.cookies.get(LEGACY_COOKIE_NAME)
        return legacy, bool(legacy)

    def capability_is_well_formed(token: str) -> bool:
        allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
        return 32 <= len(token) <= 256 and all(char in allowed for char in token)

    @router.post("/session", status_code=status.HTTP_201_CREATED)
    async def create_session(request: Request, response: Response) -> dict[str, object]:
        require_same_origin(request)
        try:
            session = await controller.create()
        except (ShadeControlClientError, RedisError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Shade session service unavailable",
                headers={"Cache-Control": "no-store"},
            ) from exc
        set_capability_cookie(response, session.capability)
        return {"status": "created", "expires_at": session.expires_at}

    @router.post("/session/identity")
    async def replace_identity(request: Request, response: Response) -> dict[str, object]:
        require_same_origin(request)
        token, _legacy = read_capability(request)
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Shade session is missing or expired",
                headers={"Cache-Control": "no-store"},
            )
        if not capability_is_well_formed(token):
            invalid = JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Shade session is missing or expired"},
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            )
            clear_capability_cookie(invalid)
            return invalid
        try:
            session = await controller.replace_identity(token)
        except ShadeControlClientError as exc:
            if exc.status_code == status.HTTP_410_GONE:
                invalid = JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Shade session is missing or expired"},
                    headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
                )
                clear_capability_cookie(invalid)
                return invalid
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Shade identity service unavailable",
                headers={"Cache-Control": "no-store"},
            ) from exc
        set_capability_cookie(response, session.capability)
        return {"status": "identity_replaced", "expires_at": session.expires_at}

    @router.get("/session")
    async def inspect_session(request: Request, response: Response) -> dict[str, object]:
        token, legacy = read_capability(request)
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Shade session is missing or expired",
                headers={"Cache-Control": "no-store"},
            )
        try:
            session = await run_in_threadpool(broker.validate, token)
        except ShadowSessionError:
            invalid = JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Shade session is missing or expired"},
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            )
            clear_capability_cookie(invalid)
            return invalid
        except RedisError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Shade session service unavailable",
                headers={"Cache-Control": "no-store"},
            ) from exc
        if legacy:
            set_capability_cookie(response, token)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return {"status": "active", "expires_at": session.expires_at}

    @router.delete("/session", status_code=status.HTTP_204_NO_CONTENT)
    async def revoke_session(request: Request, response: Response) -> Response:
        require_same_origin(request)
        token, _legacy = read_capability(request)
        if token and capability_is_well_formed(token):
            try:
                await controller.revoke(token)
            except ShadeControlClientError as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Shade session service unavailable",
                    headers={"Cache-Control": "no-store"},
                ) from exc
        cleared = Response(status_code=status.HTTP_204_NO_CONTENT)
        clear_capability_cookie(cleared)
        return cleared

    async def browser_capability(request: Request) -> str:
        token, _legacy = read_capability(request)
        if not token or not capability_is_well_formed(token):
            raise HTTPException(status_code=401, detail="Shade session is missing or expired",
                                headers={"Cache-Control": "no-store"})
        try:
            await run_in_threadpool(broker.validate, token)
        except ShadowSessionError:
            raise HTTPException(status_code=410, detail="Shade session is missing or expired",
                                headers={"Cache-Control": "no-store"}) from None
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Shade session service unavailable",
                                headers={"Cache-Control": "no-store"}) from exc
        return token

    async def browser_result(request: Request, operation):
        require_same_origin(request)
        token = await browser_capability(request)
        try:
            result = await operation(token)
            if isinstance(result, dict):
                return JSONResponse(
                    content=result,
                    headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
                )
            return result
        except ShadeControlClientError as exc:
            if exc.status_code == 410:
                raise HTTPException(status_code=410, detail="Shade session is missing or expired",
                                    headers={"Cache-Control": "no-store"}) from exc
            raise HTTPException(status_code=503, detail="Shade browser service unavailable",
                                headers={"Cache-Control": "no-store"}) from exc

    @router.get("/browser/tabs")
    async def browser_tabs(request: Request):
        return await browser_result(request, controller.browser_tabs)

    @router.post("/browser/tabs")
    async def browser_create_tab(request: Request):
        return await browser_result(request, controller.browser_create_tab)

    @router.post("/browser/navigate")
    async def browser_navigate(request: Request, payload: BrowserNavigateRequest):
        return await browser_result(request, lambda token: controller.browser_navigate(
            token, payload.target_id, payload.url))

    @router.post("/browser/screenshot")
    async def browser_screenshot(request: Request, payload: BrowserTabRequest):
        data = await browser_result(request, lambda token: controller.browser_screenshot(
            token, payload.target_id))
        return Response(data, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @router.post("/browser/input")
    async def browser_input(request: Request, payload: BrowserInputRequest):
        return await browser_result(request, lambda token: controller.browser_input(
            token, payload.target_id, payload.action))

    @router.delete("/browser/tabs")
    async def browser_close_tab(request: Request, payload: BrowserTabRequest):
        return await browser_result(request, lambda token: controller.browser_close_tab(
            token, payload.target_id))

    return router
