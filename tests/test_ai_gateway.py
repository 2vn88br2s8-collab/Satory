import httpx
import pytest
from pydantic import SecretStr

from satory.ai_gateway import (
    AIChatMessage,
    AIChatRouter,
    AIProviderError,
    AIProviderRegistry,
)
from satory.core.config import AIModelConfig, AIProviderConfig


def _provider(**overrides):
    values = {
        "id": "sample",
        "name": "Sample provider",
        "kind": "cloud",
        "base_url": "https://api.example.test/v1",
        "api_key": SecretStr("never-return-this"),
        "models": [
            AIModelConfig(id="free-model", name="Free model", cost_tier="free"),
            AIModelConfig(id="paid-model", name="Paid model", cost_tier="paid"),
        ],
    }
    values.update(overrides)
    return AIProviderConfig(**values)


def test_zero_cost_registry_exposes_only_free_models_and_never_secrets():
    registry = AIProviderRegistry([_provider()])
    result = registry.list_available()

    assert registry.zero_cost is True
    assert [model["id"] for model in result[0]["models"]] == ["free-model"]
    assert "never-return-this" not in repr(result)
    assert "api_key" not in result[0]


def test_paid_models_are_available_only_when_zero_cost_is_disabled():
    registry = AIProviderRegistry([_provider()], zero_cost=False)

    assert [model["id"] for model in registry.list_available()[0]["models"]] == [
        "free-model",
        "paid-model",
    ]


def test_provider_without_required_key_is_not_exposed():
    provider = _provider(api_key=None)
    assert AIProviderRegistry([provider], zero_cost=False).list_available() == []



def test_provider_without_key_is_advertised_only_when_byo_vault_is_enabled():
    provider = _provider(api_key=None)
    registry = AIProviderRegistry(
        [provider],
        zero_cost=True,
        include_uncredentialed=True,
    )
    result = registry.list_available()

    assert result[0]["id"] == "sample"
    assert result[0]["credential_configured"] is False
    assert result[0]["requires_api_key"] is True

def test_disabled_provider_is_not_exposed():
    provider = _provider(enabled=False)
    assert AIProviderRegistry([provider], zero_cost=False).list_available() == []


def test_local_provider_can_be_used_without_api_key_in_zero_cost_mode():
    provider = AIProviderConfig(
        id="ollama",
        name="Local Ollama",
        kind="local",
        base_url="http://ollama:11434/v1",
        requires_api_key=False,
        models=[AIModelConfig(id="qwen-coder", name="Qwen Coder", cost_tier="local")],
    )

    result = AIProviderRegistry([provider]).list_available()

    assert result[0]["id"] == "ollama"
    assert result[0]["models"][0]["cost_tier"] == "local"


def test_ai_provider_catalog_endpoint_is_authenticated_and_hides_secrets(monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    import satory.main as main

    monkeypatch.setattr(
        main,
        "settings",
        SimpleNamespace(ai_providers=[_provider()], ai_zero_cost=True),
    )
    main.app.dependency_overrides[main.get_request_context] = lambda: SimpleNamespace()
    try:
        response = TestClient(main.app).get("/api/v1/ai/providers")
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 200
    body = response.json()
    assert body["zero_cost"] is True
    assert body["providers"][0]["models"][0]["id"] == "free-model"
    assert "paid-model" not in response.text
    assert "never-return-this" not in response.text


def test_cloud_provider_requires_https_and_local_provider_accepts_internal_http():
    import pytest
    from pydantic import ValidationError

    import satory.core.config as config

    with pytest.raises(ValidationError):
        config.AIProviderConfig(
            id="unsafe",
            name="Unsafe cloud",
            kind="cloud",
            base_url="http://provider.example.test/v1",
            models=[config.AIModelConfig(id="x", name="X", cost_tier="free")],
        )

    local = config.AIProviderConfig(
        id="ollama",
        name="Ollama",
        kind="local",
        base_url="http://ollama:11434/v1",
        requires_api_key=False,
        models=[config.AIModelConfig(id="qwen", name="Qwen", cost_tier="local")],
    )
    assert local.base_url == "http://ollama:11434/v1"


def test_provider_config_rejects_duplicate_model_ids_and_paid_local_models():
    import pytest
    from pydantic import ValidationError

    import satory.core.config as config

    with pytest.raises(ValidationError):
        config.AIProviderConfig(
            id="ollama",
            name="Ollama",
            kind="local",
            base_url="http://ollama:11434/v1",
            requires_api_key=False,
            models=[
                config.AIModelConfig(id="same", name="One", cost_tier="local"),
                config.AIModelConfig(id="same", name="Two", cost_tier="local"),
            ],
        )
    with pytest.raises(ValidationError):
        config.AIProviderConfig(
            id="ollama",
            name="Ollama",
            kind="local",
            base_url="http://ollama:11434/v1",
            requires_api_key=False,
            models=[config.AIModelConfig(id="paid", name="Paid", cost_tier="paid")],
        )




@pytest.mark.asyncio
async def test_chat_router_sends_openai_compatible_request_and_returns_usage():
    captured = {}

    def respond(request):
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization")
        captured["payload"] = request.read().decode()
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "Hello from Satory"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 4,
                    "total_tokens": 16,
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = AIChatRouter([_provider()], client)
        result = await router.complete(
            provider_id="sample",
            model_id="free-model",
            messages=[AIChatMessage(role="user", content="Hello")],
            max_tokens=64,
            temperature=0.2,
        )

    assert captured["url"] == "https://api.example.test/v1/chat/completions"
    assert captured["authorization"] == "Bearer never-return-this"
    assert '"model":"free-model"' in captured["payload"]
    assert result.content == "Hello from Satory"
    assert result.total_tokens == 16
    assert result.finish_reason == "stop"


@pytest.mark.asyncio
async def test_chat_router_blocks_paid_model_in_zero_cost_mode():
    transport = httpx.MockTransport(lambda _: pytest.fail("no request"))
    async with httpx.AsyncClient(transport=transport) as client:
        router = AIChatRouter([_provider()], client, zero_cost=True)
        with pytest.raises(AIProviderError, match="Paid AI model"):
            await router.complete(
                provider_id="sample",
                model_id="paid-model",
                messages=[AIChatMessage(role="user", content="Do not spend")],
                allow_paid=True,
            )


@pytest.mark.asyncio
async def test_paid_model_requires_explicit_authorization_even_outside_zero_cost():
    def respond(_):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "authorized"}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = AIChatRouter([_provider()], client, zero_cost=False)
        with pytest.raises(AIProviderError, match="not authorized"):
            await router.complete(
                provider_id="sample",
                model_id="paid-model",
                messages=[AIChatMessage(role="user", content="No consent")],
            )
        result = await router.complete(
            provider_id="sample",
            model_id="paid-model",
            messages=[AIChatMessage(role="user", content="Explicit consent")],
            allow_paid=True,
        )

    assert result.content == "authorized"


@pytest.mark.asyncio
async def test_chat_router_sanitizes_provider_errors_and_never_falls_back():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(429, text="sensitive provider response")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = AIChatRouter([_provider()], client, zero_cost=True)
        with pytest.raises(AIProviderError, match="HTTP 429") as error:
            await router.complete(
                provider_id="sample",
                model_id="free-model",
                messages=[AIChatMessage(role="user", content="Hello")],
            )

    assert len(requests) == 1
    assert "sensitive provider response" not in str(error.value)
    assert "never-return-this" not in str(error.value)


@pytest.mark.asyncio
async def test_chat_router_rejects_unknown_or_disabled_provider_without_network_call():
    transport = httpx.MockTransport(lambda _: pytest.fail("no request"))
    async with httpx.AsyncClient(transport=transport) as client:
        router = AIChatRouter([_provider(enabled=False)], client)
        with pytest.raises(AIProviderError, match="unavailable"):
            await router.complete(
                provider_id="sample",
                model_id="free-model",
                messages=[AIChatMessage(role="user", content="Hello")],
            )


@pytest.mark.asyncio
async def test_chat_router_uses_explicit_tenant_credential_override():
    from pydantic import SecretStr

    captured = {}

    def respond(request):
        captured["authorization"] = request.headers.get("Authorization")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "BYO key used"}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        router = AIChatRouter([_provider()], client, zero_cost=False)
        result = await router.complete(
            provider_id="sample",
            model_id="free-model",
            messages=[AIChatMessage(role="user", content="Use my key")],
            credential_override=SecretStr("tenant-owned-key"),
        )

    assert captured["authorization"] == "Bearer tenant-owned-key"
    assert result.content == "BYO key used"


@pytest.mark.asyncio
async def test_chat_router_never_sends_tenant_credentials_to_local_provider():
    provider = AIProviderConfig(
        id="local",
        name="Local provider",
        kind="local",
        base_url="http://ollama:11434/v1",
        requires_api_key=False,
        models=[AIModelConfig(id="local-model", name="Local model", cost_tier="local")],
    )
    transport = httpx.MockTransport(lambda _: pytest.fail("no request"))
    async with httpx.AsyncClient(transport=transport) as client:
        router = AIChatRouter([provider], client, zero_cost=True)
        with pytest.raises(AIProviderError, match="Tenant credentials"):
            await router.complete(
                provider_id="local",
                model_id="local-model",
                messages=[AIChatMessage(role="user", content="Analyze")],
                credential_override=SecretStr("tenant-secret"),
            )


@pytest.mark.asyncio
async def test_chat_router_rejects_untyped_or_empty_tenant_credentials():
    transport = httpx.MockTransport(lambda _: pytest.fail("no request"))
    async with httpx.AsyncClient(transport=transport) as client:
        router = AIChatRouter([_provider()], client, zero_cost=True)
        for override in ("tenant-secret", SecretStr("")):
            with pytest.raises(AIProviderError, match="Tenant credentials"):
                await router.complete(
                    provider_id="sample",
                    model_id="free-model",
                    messages=[AIChatMessage(role="user", content="Analyze")],
                    credential_override=override,
                )
