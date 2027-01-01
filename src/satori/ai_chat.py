"""AI Gateway chat endpoint.

Connects encrypted BYO credentials to LLM execution via the existing
AIChatRouter. Every call is user-initiated; the system never chats
autonomously. Requests are audited without logging keys.
"""

from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status

from satori.ai_credentials import (
    AICredentialVault,
    CredentialVaultError,
    resolve_ai_credential,
)
from satori.ai_gateway import AIChatMessage, AIChatRouter, AIProviderError
from satori.auth import AuthenticatedRequest, get_request_context
from satori.core.config import get_settings
from satori.schemas import AIChatRequest, AIChatResponse

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])

_settings = get_settings()
_ai_client = httpx.AsyncClient(timeout=30.0)
_ai_router = AIChatRouter(
    providers=_settings.ai_providers,
    client=_ai_client,
    zero_cost=_settings.ai_zero_cost,
)


def _require_active_user(request: AuthenticatedRequest) -> AuthenticatedRequest:
    if request.workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Workspace-ID header is required",
        )
    return request


@router.post("/chat", tags=["ai"])
async def ai_chat(
    payload: AIChatRequest,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Send a chat message to a configured AI provider.

    The user must have previously stored encrypted credentials for the
    provider in osint.ai_provider_credentials. The key is retrieved from
    the vault, used once, and never logged.
    """
    _require_active_user(request)

    provider_id = payload.provider_id
    messages = [AIChatMessage(role=m.role, content=m.content) for m in payload.messages]

    vault = AICredentialVault()
    credential = None
    try:
        resolved = resolve_ai_credential(
            request.connection,
            vault,
            provider_id=provider_id,
            user_id=request.user_id,
            workspace_id=request.workspace_id,
        )
        if resolved is not None:
            credential = resolved.secret
    except CredentialVaultError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Credential vault error",
        ) from exc

    try:
        completion = await _ai_router.complete(
            provider_id=provider_id,
            model_id="default",
            messages=messages,
            credential_override=credential,
        )
    except AIProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI provider request failed",
        ) from exc

    return AIChatResponse(
        role="assistant",
        content=completion.content,
        provider_id=completion.provider_id,
        model=completion.model_id,
        usage={
            "prompt_tokens": completion.prompt_tokens,
            "completion_tokens": completion.completion_tokens,
            "total_tokens": completion.total_tokens,
        },
    ).model_dump()


@router.get("/providers", tags=["ai"])
def list_ai_providers(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """List configured AI providers (metadata only, no credentials)."""
    _require_active_user(request)

    providers = []
    for provider_id in _settings.ai_providers:
        providers.append(
            {
                "provider_id": provider_id,
                "enabled": True,
                "requires_credentials": True,
            }
        )

    return {
        "providers": providers,
        "zero_cost": _settings.ai_zero_cost,
    }
