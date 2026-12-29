"""Track article-body chunk provenance separately from feed summaries.

Revision ID: 0006_article_chunk_provenance
Revises: 0005_article_fetch_results
"""

from alembic import op

revision = "0006_article_chunk_provenance"
down_revision = "0005_article_fetch_results"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE osint.document_chunks
            ADD COLUMN content_origin varchar(32) NOT NULL
                DEFAULT 'feed_title_summary'
                CHECK (content_origin IN ('feed_title_summary', 'article_body')),
            ADD COLUMN article_fetch_result_id uuid
                REFERENCES osint.article_fetch_results(id) ON DELETE RESTRICT,
            ADD CONSTRAINT document_chunks_article_provenance_check
                CHECK (
                    (content_origin = 'feed_title_summary'
                        AND article_fetch_result_id IS NULL)
                    OR
                    (content_origin = 'article_body'
                        AND article_fetch_result_id IS NOT NULL)
                );

        CREATE INDEX article_chunks_fetch_result_idx
            ON osint.document_chunks (article_fetch_result_id, chunk_index)
            WHERE article_fetch_result_id IS NOT NULL;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        DROP INDEX IF EXISTS osint.article_chunks_fetch_result_idx;
        ALTER TABLE osint.document_chunks
            DROP CONSTRAINT IF EXISTS document_chunks_article_provenance_check,
            DROP COLUMN IF EXISTS article_fetch_result_id,
            DROP COLUMN IF EXISTS content_origin;
        """
    )
