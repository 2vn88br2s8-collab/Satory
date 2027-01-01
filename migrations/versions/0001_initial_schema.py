"""Create the initial Satori PostgreSQL schema.

Revision ID: 0001_initial_schema
Revises:
"""

import re
from pathlib import Path

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    repository_root = Path(__file__).resolve().parents[2]
    ddl_path = repository_root / "database" / "ddl" / "001_initial_schema.sql"
    sql = ddl_path.read_text(encoding="utf-8")
    sql = re.sub(r"(?im)^\s*BEGIN;\s*", "", sql, count=1)
    sql = re.sub(r"(?im)^\s*COMMIT;\s*$", "", sql, count=1)
    op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    raise RuntimeError(
        "The initial schema is a forward-only baseline. Restore a database backup "
        "instead of automatically dropping the Satori schema."
    )
