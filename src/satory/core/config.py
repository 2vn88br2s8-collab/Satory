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


@lru_cache
def get_settings() -> Settings:
    return Settings()
