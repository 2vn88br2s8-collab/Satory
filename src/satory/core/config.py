from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SATORY_",
        env_file=".env",
        extra="ignore",
    )

    ingestion_database_url: str | None = None
    database_url: str = (
        "postgresql+psycopg://satory_app:change-this-app-password@localhost:5432/satory"
    )
    migration_database_url: str | None = None
    app_name: str = "Satory API"
    environment: str = "development"
    raw_storage_root: Path = Path("/var/lib/satory/raw")
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    redis_url: str | None = None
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
