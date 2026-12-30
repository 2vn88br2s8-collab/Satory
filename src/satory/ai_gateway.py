from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from satory.core.config import AIProviderConfig


class AIProviderRegistry:
    """Expose only configured model metadata; never serialize provider credentials."""

    def __init__(
        self,
        providers: list[AIProviderConfig],
        *,
        zero_cost: bool = True,
        include_uncredentialed: bool = False,
    ) -> None:
        self._providers = providers
        self._zero_cost = zero_cost
        self._include_uncredentialed = include_uncredentialed

    @property
    def zero_cost(self) -> bool:
        return self._zero_cost

    def list_available(self) -> list[dict[str, object]]:
        available: list[dict[str, object]] = []
        for provider in self._providers:
            if not provider.enabled:
                continue
            if (
                provider.requires_api_key
                and not provider.api_key
                and not self._include_uncredentialed
            ):
                continue
            models = [
                model
                for model in provider.models
                if not self._zero_cost or model.cost_tier in {"free", "local"}
            ]
            if not models:
                continue
            available.append(
                {
                    "id": provider.id,
                    "name": provider.name,
                    "kind": provider.kind,
                    "requires_api_key": provider.requires_api_key,
                    "credential_configured": (
                        not provider.requires_api_key or bool(provider.api_key)
                    ),
                    "models": [
                        {
                            "id": model.id,
                            "name": model.name,
                            "cost_tier": model.cost_tier,
                            "supports_tools": model.supports_tools,
                            "context_window": model.context_window,
                        }
                        for model in models
                    ],
                }
            )
        return available


class AIChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=100_000)


@dataclass(frozen=True, slots=True)
class AICompletion:
    provider_id: str
    model_id: str
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    finish_reason: str | None = None


class AIProviderError(RuntimeError):
    """Sanitized provider failure; never includes response bodies or credentials."""


class AIChatRouter:
    """Route one explicit chat request to one preconfigured OpenAI-compatible provider.

    This service intentionally does not perform automatic fallback. Paid models require
    both ZERO-COST to be disabled and an explicit allow_paid=True from trusted server code.
    User-facing paid execution must additionally wait for per-user encrypted credentials.
    """

    def __init__(
        self,
        providers: list[AIProviderConfig],
        client: httpx.AsyncClient,
        *,
        zero_cost: bool = True,
    ) -> None:
        self._providers = {provider.id: provider for provider in providers}
        self._client = client
        self._zero_cost = zero_cost

    async def complete(
        self,
        *,
        provider_id: str,
        model_id: str,
        messages: Sequence[AIChatMessage],
        max_tokens: int | None = None,
        temperature: float | None = None,
        allow_paid: bool = False,
        credential_override=None,
    ) -> AICompletion:
        provider = self._providers.get(provider_id)
        if provider is None or not provider.enabled:
            raise AIProviderError("AI provider is unavailable")

        model = next((item for item in provider.models if item.id == model_id), None)
        if model is None:
            raise AIProviderError("AI model is unavailable")
        if model.cost_tier == "paid" and (self._zero_cost or not allow_paid):
            raise AIProviderError("Paid AI model is not authorized for this request")
        if credential_override is not None and (
            provider.kind != "cloud"
            or not provider.requires_api_key
            or not isinstance(credential_override, SecretStr)
            or not credential_override.get_secret_value()
        ):
            raise AIProviderError("Tenant credentials are not allowed for this provider")
        api_key = (
            credential_override.get_secret_value()
            if credential_override is not None
            else provider.api_key.get_secret_value()
            if provider.api_key is not None
            else None
        )
        if provider.requires_api_key and not api_key:
            raise AIProviderError("AI provider credentials are not configured")
        if not messages or len(messages) > 100:
            raise ValueError("messages must contain between 1 and 100 items")
        if max_tokens is not None and not 1 <= max_tokens <= 131_072:
            raise ValueError("max_tokens must be between 1 and 131072")
        if temperature is not None and not 0 <= temperature <= 2:
            raise ValueError("temperature must be between 0 and 2")

        payload: dict[str, object] = {
            "model": model.id,
            "messages": [message.model_dump() for message in messages],
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if temperature is not None:
            payload["temperature"] = temperature

        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        try:
            response = await self._client.post(
                f"{provider.base_url}/chat/completions",
                json=payload,
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise AIProviderError("AI provider request timed out") from exc
        except httpx.HTTPError as exc:
            raise AIProviderError("AI provider request failed") from exc

        if response.is_error:
            raise AIProviderError(f"AI provider returned HTTP {response.status_code}")
        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AIProviderError("AI provider returned an invalid completion response") from exc
        if not isinstance(content, str):
            raise AIProviderError("AI provider returned an unsupported completion content type")

        usage = body.get("usage") if isinstance(body, dict) else None
        if not isinstance(usage, dict):
            usage = {}

        def token_count(key: str) -> int | None:
            value = usage.get(key)
            return value if isinstance(value, int) and value >= 0 else None

        finish_reason = body["choices"][0].get("finish_reason")
        return AICompletion(
            provider_id=provider.id,
            model_id=model.id,
            content=content,
            prompt_tokens=token_count("prompt_tokens"),
            completion_tokens=token_count("completion_tokens"),
            total_tokens=token_count("total_tokens"),
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        )
