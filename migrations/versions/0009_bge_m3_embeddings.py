"""Finalize the BGE-M3 embedding dimension and vector index.

Revision ID: 0009_bge_m3_embeddings
Revises: 0008_document_chunk_fts
"""

from alembic import op

revision = "0009_bge_m3_embeddings"
down_revision = "0008_document_chunk_fts"
branch_labels = None
depends_on = None

MODEL_KEY = "BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181"


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        f"""
        ALTER TABLE osint.document_embeddings
            ADD CONSTRAINT document_embeddings_bge_m3_dimension_check
            CHECK (
                model_key <> '{MODEL_KEY}'
                OR vector_dims(embedding) = 1024
            );

        CREATE INDEX document_embeddings_bge_m3_hnsw
            ON osint.document_embeddings
            USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
            WHERE model_key = '{MODEL_KEY}';

        GRANT SELECT ON osint.document_embeddings TO satory_app;
        GRANT SELECT, INSERT ON osint.document_embeddings TO satory_worker;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        DROP INDEX IF EXISTS osint.document_embeddings_bge_m3_hnsw;
        ALTER TABLE osint.document_embeddings
            DROP CONSTRAINT IF EXISTS document_embeddings_bge_m3_dimension_check;
        REVOKE SELECT ON osint.document_embeddings FROM satory_app;
        REVOKE SELECT, INSERT ON osint.document_embeddings FROM satory_worker;
        """
    )
