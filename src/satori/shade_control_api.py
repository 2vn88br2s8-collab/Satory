"""Private control-plane API for the isolated Shade runtime controller.

Deploy separately from the public Satori API on a private network with TLS.
Never expose this router to the public ingress or mount Docker into the public API.
"""
from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from satori.shade_controller import (
    ShadeControllerError,
    ShadeControllerSessionError,
    ShadeSessionController,
)


class CapabilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability: SecretStr

    @field_validator("capability")
    @classmethod
    def validate_capability(cls, value: SecretStr) -> SecretStr:
        token = value.get_secret_value()
        allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
        if not 32 <= len(token) <= 256 or any(char not in allowed for char in token):
            raise ValueError("invalid Shade capability")
        return value


def create_shade_control_router(
    controller: ShadeSessionController, *, shared_secret: str
) -> APIRouter:
    if len(shared_secret) < 32:
        raise ValueError("Shade control secret must contain at least 256 bits")
    router = APIRouter(prefix="/internal/v1/shade", tags=["shade-control"])

    def authorize(authorization: str | None) -> None:
        expected = "Bearer " + shared_secret
        if authorization is None or not hmac.compare_digest(authorization, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Shade control authentication failed",
                headers={
                    "WWW-Authenticate": "Bearer",
                    "Cache-Control": "no-store",
                    "Pragma": "no-cache",
                },
            )

    @router.post("/sessions", status_code=status.HTTP_201_CREATED)
    async def create_session(
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, object]:
        authorize(authorization)
        try:
            token, session = await controller.create()
        except ShadeControllerError as exc:
            raise HTTPException(
                status_code=503,
                detail="Shade controller unavailable",
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            ) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return {"capability": token, "expires_at": session.expires_at}

    @router.post("/sessions/identity")
    async def replace_identity(
        payload: CapabilityInput,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, object]:
        authorize(authorization)
        try:
            token, session = await controller.replace_identity(
                payload.capability.get_secret_value()
            )
        except ShadeControllerSessionError as exc:
            raise HTTPException(
                status_code=410,
                detail="Shade session is missing or expired",
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            ) from exc
        except ShadeControllerError as exc:
            raise HTTPException(
                status_code=503,
                detail="Shade identity service unavailable",
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            ) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return {"capability": token, "expires_at": session.expires_at}

    @router.delete("/sessions")
    async def revoke_session(
        payload: CapabilityInput,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ) -> Response:
        authorize(authorization)
        try:
            await controller.revoke(payload.capability.get_secret_value())
        except ShadeControllerError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return Response(status_code=status.HTTP_204_NO_CONTENT, headers=response.headers)

    return router
