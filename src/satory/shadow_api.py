"""Anonymous Shadow session HTTP endpoints with strict browser cookie controls.

This module handles session capabilities only. It does not proxy pages, accept
destinations, or retain user/browsing metadata.
"""
from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from satory.shadow_redis import (
    RedisShadowSessionBroker,
    ShadowSessionCapacityError,
    ShadowSessionError,
)

COOKIE_NAME = "satory_shadow"
COOKIE_PATH = "/api/v1/shadow"
SESSION_TTL_SECONDS = 900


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


def create_shadow_router(
    broker: RedisShadowSessionBroker,
    *,
    allowed_origins: set[str] | None = None,
    secure_cookie: bool = True,
) -> APIRouter:
    """Create cookie-only anonymous session routes; never return the token."""
    router = APIRouter(prefix="/api/v1/shadow", tags=["shadow"])
    origins = allowed_origins or set()

    def require_same_origin(request: Request) -> None:
        if not _origin_allowed(request, origins):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Shadow session request origin is not allowed",
            )

    @router.post("/session", status_code=status.HTTP_201_CREATED)
    def create_session(request: Request, response: Response) -> dict[str, object]:
        require_same_origin(request)
        try:
            token, session = broker.create()
        except ShadowSessionCapacityError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Shadow is temporarily at capacity",
            ) from exc
        except RedisError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Shadow session service unavailable",
            ) from exc
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            max_age=SESSION_TTL_SECONDS,
            path=COOKIE_PATH,
            secure=secure_cookie,
            httponly=True,
            samesite="strict",
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return {"status": "created", "expires_at": session.expires_at}

    @router.get("/session")
    def inspect_session(request: Request, response: Response) -> dict[str, object]:
        token = request.cookies.get(COOKIE_NAME)
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Shadow session is missing or expired",
            )
        try:
            session = broker.validate(token)
        except ShadowSessionError as exc:
            invalid = JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Shadow session is missing or expired"},
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            )
            invalid.delete_cookie(
                COOKIE_NAME,
                path=COOKIE_PATH,
                secure=secure_cookie,
                httponly=True,
                samesite="strict",
            )
            return invalid
        except RedisError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Shadow session service unavailable",
            ) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return {"status": "active", "expires_at": session.expires_at}

    @router.delete("/session", status_code=status.HTTP_204_NO_CONTENT)
    def revoke_session(request: Request, response: Response) -> Response:
        require_same_origin(request)
        token = request.cookies.get(COOKIE_NAME)
        if token:
            try:
                broker.revoke(token)
            except ShadowSessionError:
                pass
            except RedisError as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Shadow session service unavailable",
                ) from exc
        response.delete_cookie(
            COOKIE_NAME,
            path=COOKIE_PATH,
            secure=secure_cookie,
            httponly=True,
            samesite="strict",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    return router
