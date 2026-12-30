from pydantic import SecretStr

from satory.ai_gateway import AIProviderRegistry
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
