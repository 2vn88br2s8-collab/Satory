"""Persist policy-approved article fetches with immutable source provenance.

Revision ID: 0005_article_fetch_results
Revises: 0004_oidc_identity_resolver
"""

from alembic import op

revision = "0005_article_fetch_results"
down_revision = "0004_oidc_identity_resolver"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE TABLE osint.article_fetch_results (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            document_version_id uuid NOT NULL
                REFERENCES osint.document_versions(id) ON DELETE RESTRICT,
            source_id uuid NOT NULL REFERENCES osint.sources(id) ON DELETE RESTRICT,
            raw_object_id uuid NOT NULL REFERENCES osint.raw_objects(id) ON DELETE RESTRICT,
            policy_version_id uuid NOT NULL
                REFERENCES osint.source_policy_versions(id) ON DELETE RESTRICT,
            canonical_url text NOT NULL,
            extracted_text text NOT NULL CHECK (length(btrim(extracted_text)) > 0),
            content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
            extraction_method varchar(80) NOT NULL,
            fetched_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (document_version_id, content_sha256)
        );

        CREATE INDEX article_fetch_results_document_version_idx
            ON osint.article_fetch_results (document_version_id, fetched_at DESC);

        GRANT SELECT, INSERT ON osint.article_fetch_results TO satory_worker;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "DROP TABLE IF EXISTS osint.article_fetch_results"
    )
