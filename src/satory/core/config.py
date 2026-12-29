from functools import lru_cache
from pathlib import Path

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
    firms_map_key: str | None = None
    windy_webcams_api_key: str | None = None
    fred_api_token: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
