from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from satory.core.config import get_settings


def build_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )


engine = build_engine()


def check_database() -> None:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
