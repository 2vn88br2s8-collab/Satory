from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

from satori.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )


def check_database() -> None:
    with get_engine().connect() as connection:
        connection.execute(text("SELECT 1"))


def set_rls_context(connection: Connection, *, user_id: str, workspace_id: str) -> None:
    """Set transaction-local identity for PostgreSQL row-level security policies.

    Call only after authenticating the user and verifying workspace membership.
    Both values are cleared automatically when the transaction ends.
    """
    connection.execute(
        text(
            "SELECT set_config('app.user_id', :user_id, true), "
            "set_config('app.workspace_id', :workspace_id, true)"
        ),
        {"user_id": str(user_id), "workspace_id": str(workspace_id)},
    )


@lru_cache
def get_ingestion_engine() -> Engine:
    settings = get_settings()
    database_url = settings.ingestion_database_url or settings.database_url
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=2,
    )


@lru_cache
def get_admin_engine() -> Engine:
    settings = get_settings()
    database_url = settings.migration_database_url or settings.database_url
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=1,
    )
