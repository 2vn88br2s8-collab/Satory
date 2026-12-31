from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)


class AIModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    cost_tier: Literal["free", "paid", "local"]
    supports_tools: bool = False
    context_window: int | None = Field(default=None, ge=1, le=2_000_000)


class AIProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["local", "cloud"]
    base_url: str = Field(min_length=8, max_length=500)
    api_key: SecretStr | None = None
    requires_api_key: bool = True
    enabled: bool = True
    models: list[AIModelConfig] = Field(min_length=1, max_length=100)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str, info) -> str:
        parsed = urlsplit(value)
        allowed_schemes = {"https"} if info.data.get("kind") == "cloud" else {"http", "https"}
        if (
            parsed.scheme not in allowed_schemes
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("AI provider URL must be an absolute safe HTTP(S) base URL")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_model_tiers(self):
        if self.kind == "local" and any(
            model.cost_tier == "paid" for model in self.models
        ):
            raise ValueError("local provider models cannot be marked as paid")
        if self.kind == "cloud" and any(
            model.cost_tier == "local" for model in self.models
        ):
            raise ValueError("cloud provider models cannot be marked as local")
        if len({model.id for model in self.models}) != len(self.models):
            raise ValueError("AI model IDs must be unique within a provider")
        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SATORY_",
        env_file=".env",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Prefer the new SATORI_ prefix while keeping SATORY_ compatible."""
        satori_env = EnvSettingsSource(settings_cls, env_prefix="SATORI_")
        satori_dotenv = DotEnvSettingsSource(
            settings_cls,
            env_prefix="SATORI_",
            env_file=".env",
        )
        return (
            init_settings,
            satori_env,
            env_settings,
            satori_dotenv,
            dotenv_settings,
            file_secret_settings,
        )

    ingestion_database_url: str | None = None
    database_url: str = (
        "postgresql+psycopg://satory_app:change-this-app-password@localhost:5432/satory"
    )
    migration_database_url: str | None = None
    app_name: str = "Satori API"
    environment: str = "development"
    raw_storage_root: Path = Path("/var/lib/satory/raw")
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    redis_url: str | None = None
    shade_control_url: str | None = None
    shade_control_secret: SecretStr | None = None
    shade_control_timeout_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    shade_control_ca_file: str | None = None
    shade_control_client_cert_file: str | None = None
    shade_control_client_key_file: str | None = None
    shade_runtime_browser_image: str | None = None
    shade_runtime_gateway_image: str | None = None
    shade_runtime_max_sessions: int = Field(default=64, ge=1, le=4096)
    shade_docker_socket_path: str = "/var/run/docker.sock"
    shade_docker_gateway_url: str | None = None
    shade_docker_gateway_secret: SecretStr | None = None
    shade_docker_gateway_ca_file: str | None = None
    shade_docker_gateway_client_cert_file: str | None = None
    shade_docker_gateway_client_key_file: str | None = None
    shade_namespace: str = Field(default="default", pattern=r"^[a-z0-9_-]{1,48}$")
    shade_controller_bind_host: str = "127.0.0.1"
    shade_controller_port: int = Field(default=8081, ge=1024, le=65535)
    cors_allowed_origins: list[str] = Field(default_factory=list)
    osm_rate_limit_requests: int = Field(default=60, ge=1, le=10_000)
    osm_rate_limit_window_seconds: float = Field(default=60.0, gt=0, le=3600)
    object_storage_backend: str = "file"
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_prefix: str = "satory/raw"
    embedding_endpoint: str | None = None
    embedding_api_key: str | None = None
    embedding_model_key: str = (
        "BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181"
    )
    embedding_dimension: int = 1024
    embedding_batch_size: int = 16
    fred_api_token: str | None = None
    faostat_api_token: SecretStr | None = None
    google_fact_check_api_key: SecretStr | None = None
    ai_zero_cost: bool = True
    ai_providers: list[AIProviderConfig] = Field(default_factory=list)
    ai_credentials_encryption_key: SecretStr | None = None
    community_session_secret: SecretStr | None = None
    platform_admin_user_ids: set[UUID] = Field(default_factory=set)

    @model_validator(mode="after")
    def validate_shade_control_settings(self):
        secret = (
            self.shade_control_secret.get_secret_value()
            if self.shade_control_secret is not None
            else ""
        )
        if bool(self.shade_control_url) != bool(secret):
            raise ValueError(
                "Shade controller URL and shared secret must be configured together"
            )
        if secret and len(secret) < 32:
            raise ValueError("Shade controller secret must contain at least 256 bits")
        if bool(self.shade_docker_gateway_url) != bool(self.shade_docker_gateway_secret):
            raise ValueError("Shade Docker gateway URL and secret must be configured together")
        if (
            self.shade_docker_gateway_url
            and self.environment.lower() == "production"
            and urlsplit(self.shade_docker_gateway_url).scheme != "https"
        ):
            raise ValueError("production Shade Docker gateway URL must use HTTPS")
        if self.shade_docker_gateway_secret and len(
            self.shade_docker_gateway_secret.get_secret_value()
        ) < 32:
            raise ValueError("Shade Docker gateway secret must contain at least 256 bits")
        if bool(self.shade_docker_gateway_client_cert_file) != bool(
            self.shade_docker_gateway_client_key_file
        ):
            raise ValueError("Shade Docker gateway client certificate and key must be paired")
        if self.shade_docker_gateway_url and self.environment.lower() == "production":
            if not self.shade_docker_gateway_ca_file:
                raise ValueError("production Shade Docker gateway requires a trusted CA")
            if not self.shade_docker_gateway_client_cert_file:
                raise ValueError("production Shade Docker gateway requires mTLS client identity")
        if bool(self.shade_control_client_cert_file) != bool(self.shade_control_client_key_file):
            raise ValueError("Shade controller client certificate and key must be paired")
        if self.shade_control_url and self.environment.lower() == "production":
            if urlsplit(self.shade_control_url).scheme != "https":
                raise ValueError("production Shade controller URL must use HTTPS")
            if not self.shade_control_ca_file or not self.shade_control_client_cert_file:
                raise ValueError("production Shade controller requires trusted CA and mTLS client identity")
        if self.shade_control_url and not self.redis_url:
            raise ValueError("Shade public API requires shared Redis")
        if (
            self.shade_control_url
            and self.environment.lower() == "production"
            and urlsplit(self.shade_control_url).scheme != "https"
        ):
            raise ValueError("production Shade controller URL must use HTTPS")
        return self

    @field_validator("cors_allowed_origins")
    @classmethod
    def validate_cors_allowed_origins(cls, origins: list[str]) -> list[str]:
        normalized: list[str] = []
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or "*" in parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in {"", "/"}
                or parsed.query
                or parsed.fragment
                or origin == "*"
            ):
                raise ValueError(
                    "CORS origins must be exact HTTP(S) origins; wildcards are forbidden"
                )
            normalized.append(f"{parsed.scheme}://{parsed.netloc}")
        return list(dict.fromkeys(normalized))


@lru_cache
def get_settings() -> Settings:
    return Settings()
