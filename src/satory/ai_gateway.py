from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from satory.core.config import AIModelConfig, AIProviderConfig


class AIProviderRegistry:
    """Expose only configured model metadata; never serialize provider credentials."""

    def __init__(
        self,
        providers: list[AIProviderConfig],
        *,
        zero_cost: bool = True,
    ) -> None:
        self._providers = providers
        self._zero_cost = zero_cost

    @property
    def zero_cost(self) -> bool:
        return self._zero_cost

    def list_available(self) -> list[dict[str, object]]:
        available: list[dict[str, object]] = []
        for provider in self._providers:
            if not provider.enabled:
                continue
            if provider.requires_api_key and not provider.api_key:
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
