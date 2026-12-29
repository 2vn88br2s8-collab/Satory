from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SATORY_",
        env_file=".env",
        extra="ignore",
    )

    database_url: str = (
        "postgresql+psycopg://satory:change-this-local-password@localhost:5432/satory"
    )
    app_name: str = "Satory API"
    environment: str = "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
