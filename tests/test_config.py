import pytest
from pydantic import ValidationError

from satori.core.config import Settings


def test_cors_origins_are_exact_and_normalized():
    settings = Settings(
        _env_file=None,
        cors_allowed_origins=[
            "https://app.example.com/",
            "https://app.example.com",
            "http://localhost:5173",
        ],
    )
    assert settings.cors_allowed_origins == [
        "https://app.example.com",
        "http://localhost:5173",
    ]


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "https://*.example.com",
        "https://app.example.com/path",
        "https://user:password@app.example.com",
        "file:///tmp",
    ],
)
def test_cors_rejects_wildcard_and_non_origin_values(origin):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, cors_allowed_origins=[origin])


def test_redis_url_is_optional_and_configurable():
    assert Settings(_env_file=None).redis_url is None
    configured = Settings(_env_file=None, redis_url="redis://localhost:6379/0")
    assert configured.redis_url == "redis://localhost:6379/0"


def test_osm_rate_limit_settings_have_safe_defaults_and_allow_overrides():
    defaults = Settings(_env_file=None)
    assert defaults.osm_rate_limit_requests == 60
    assert defaults.osm_rate_limit_window_seconds == 60

    configured = Settings(
        _env_file=None,
        osm_rate_limit_requests=120,
        osm_rate_limit_window_seconds=30,
    )
    assert configured.osm_rate_limit_requests == 120
    assert configured.osm_rate_limit_window_seconds == 30


@pytest.mark.parametrize(
    "overrides",
    [
        {"osm_rate_limit_requests": 0},
        {"osm_rate_limit_requests": 10_001},
        {"osm_rate_limit_window_seconds": 0},
        {"osm_rate_limit_window_seconds": 3601},
    ],
)
def test_osm_rate_limit_settings_reject_out_of_range_values(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)

def test_faostat_bearer_token_is_secret_and_optional():
    defaults = Settings(_env_file=None)
    assert defaults.faostat_api_token is None

    configured = Settings(_env_file=None, faostat_api_token="sensitive-test-token")
    assert configured.faostat_api_token.get_secret_value() == "sensitive-test-token"
    assert "sensitive-test-token" not in repr(configured)



def test_satori_environment_prefix_is_supported(monkeypatch):
    monkeypatch.setenv("SATORI_REDIS_URL", "redis://satori:6379/0")
    monkeypatch.delenv("SATORY_REDIS_URL", raising=False)

    settings = Settings(_env_file=None)

    assert settings.redis_url == "redis://satori:6379/0"


def test_legacy_satory_environment_prefix_remains_supported(monkeypatch):
    monkeypatch.delenv("SATORI_REDIS_URL", raising=False)
    monkeypatch.setenv("SATORY_REDIS_URL", "redis://legacy:6379/0")

    settings = Settings(_env_file=None)

    assert settings.redis_url == "redis://legacy:6379/0"


def test_satori_environment_prefix_takes_precedence(monkeypatch):
    monkeypatch.setenv("SATORI_REDIS_URL", "redis://new:6379/0")
    monkeypatch.setenv("SATORY_REDIS_URL", "redis://old:6379/0")

    settings = Settings(_env_file=None)

    assert settings.redis_url == "redis://new:6379/0"


def test_shade_controller_settings_require_url_secret_and_shared_redis_together():
    from pydantic import SecretStr

    with pytest.raises(ValidationError):
        Settings(_env_file=None, shade_control_url="https://shade.internal")

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            shade_control_url="https://shade.internal",
            shade_control_secret=SecretStr("s" * 48),
        )

    configured = Settings(
        _env_file=None,
        redis_url="redis://localhost:6379/0",
        shade_control_url="https://shade.internal",
        shade_control_secret=SecretStr("s" * 48),
    )
    assert configured.shade_control_url == "https://shade.internal"
    assert configured.shade_control_secret.get_secret_value() == "s" * 48


def test_shade_controller_timeout_is_bounded():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, shade_control_timeout_seconds=0.5)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, shade_control_timeout_seconds=31)


def test_shade_controller_rejects_short_shared_secret():
    from pydantic import SecretStr

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            redis_url="redis://localhost:6379/0",
            shade_control_url="https://shade.internal",
            shade_control_secret=SecretStr("too-short"),
        )


def test_production_shade_controller_url_must_use_https():
    from pydantic import SecretStr

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            environment="production",
            redis_url="redis://localhost:6379/0",
            shade_control_url="http://127.0.0.1:8081",
            shade_control_secret=SecretStr("s" * 48),
        )
