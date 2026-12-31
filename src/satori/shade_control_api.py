"""Private control-plane API for the isolated Shade runtime controller.

Deploy separately from the public Satori API on a private network with TLS.
Never expose this router to the public ingress or mount Docker into the public API.
"""
from __future__ import annotations

import hmac
import re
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


class BrowserTabInput(CapabilityInput):
    target_id: str = Field(min_length=8, max_length=64)

    @field_validator("target_id")
    @classmethod
    def validate_target_id(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9A-Fa-f-]{8,64}", value):
            raise ValueError("invalid browser target")
        return value


class BrowserNavigateInput(BrowserTabInput):
    url: str = Field(min_length=1, max_length=4096)


class BrowserInputPayload(BrowserTabInput):
    action: dict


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

    def no_store(response: Response) -> None:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"

    async def browser_operation(operation):
        try:
            return await operation
        except ShadeControllerSessionError as exc:
            raise HTTPException(
                status_code=410,
                detail="Shade session is missing or expired",
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            ) from exc
        except ShadeControllerError as exc:
            raise HTTPException(
                status_code=503,
                detail="Shade browser service unavailable",
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            ) from exc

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
        no_store(response)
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
        no_store(response)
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
            raise HTTPException(
                status_code=503,
                detail="Shade session service unavailable",
                headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            ) from exc
        no_store(response)
        return Response(status_code=status.HTTP_204_NO_CONTENT, headers=response.headers)

    @router.post("/browser/tabs")
    async def browser_tabs(
        payload: CapabilityInput,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ):
        authorize(authorization)
        result = await browser_operation(
            controller.browser_tabs(payload.capability.get_secret_value())
        )
        no_store(response)
        return result

    @router.post("/browser/tabs/create")
    async def browser_create_tab(
        payload: CapabilityInput,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ):
        authorize(authorization)
        result = await browser_operation(
            controller.browser_create_tab(payload.capability.get_secret_value())
        )
        no_store(response)
        return result

    @router.post("/browser/navigate")
    async def browser_navigate(
        payload: BrowserNavigateInput,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ):
        authorize(authorization)
        result = await browser_operation(controller.browser_navigate(
            payload.capability.get_secret_value(), payload.target_id, payload.url
        ))
        no_store(response)
        return result

    @router.post("/browser/screenshot")
    async def browser_screenshot(
        payload: BrowserTabInput,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ):
        authorize(authorization)
        data = await browser_operation(controller.browser_screenshot(
            payload.capability.get_secret_value(), payload.target_id
        ))
        return Response(
            content=data,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    @router.post("/browser/input")
    async def browser_input(
        payload: BrowserInputPayload,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ):
        authorize(authorization)
        result = await browser_operation(controller.browser_input(
            payload.capability.get_secret_value(), payload.target_id, payload.action
        ))
        no_store(response)
        return result

    @router.post("/browser/tabs/close")
    async def browser_close_tab(
        payload: BrowserTabInput,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ):
        authorize(authorization)
        result = await browser_operation(controller.browser_close_tab(
            payload.capability.get_secret_value(), payload.target_id
        ))
        no_store(response)
        return result

    return router
