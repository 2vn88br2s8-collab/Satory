"""Add multilingual-safe PostgreSQL full-text search over document chunks.

Revision ID: 0008_document_chunk_fts
Revises: 0007_article_policy_lock
"""

from alembic import op

revision = "0008_document_chunk_fts"
down_revision = "0007_article_policy_lock"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE INDEX ix_document_chunks_fts
            ON osint.document_chunks
            USING gin (to_tsvector('simple'::regconfig, text_content));
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "DROP INDEX IF EXISTS osint.ix_document_chunks_fts"
    )
