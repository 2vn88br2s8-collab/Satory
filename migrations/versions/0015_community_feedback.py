"""Add anonymous community board, reports, and product feedback.

Revision ID: 0015_community_feedback
Revises: 0014_ai_provider_credentials
"""

from alembic import op

revision = "0015_community_feedback"
down_revision = "0014_ai_provider_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE TABLE osint.community_posts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            post_type varchar(16) NOT NULL
                CHECK (post_type IN ('thread', 'comment')),
            parent_post_id uuid
                REFERENCES osint.community_posts(id) ON DELETE CASCADE,
            author_token_hash bytea NOT NULL
                CHECK (octet_length(author_token_hash) = 32),
            title varchar(180),
            body text NOT NULL
                CHECK (length(btrim(body)) BETWEEN 1 AND 8000),
            content_sha256 bytea NOT NULL
                CHECK (octet_length(content_sha256) = 32),
            moderation_status varchar(16) NOT NULL DEFAULT 'pending'
                CHECK (moderation_status IN ('pending', 'visible', 'hidden', 'removed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK (
                (post_type = 'thread' AND parent_post_id IS NULL AND title IS NOT NULL)
                OR
                (post_type = 'comment' AND parent_post_id IS NOT NULL AND title IS NULL)
            ),
            CHECK (title IS NULL OR length(btrim(title)) BETWEEN 1 AND 180)
        );

        CREATE INDEX ix_community_posts_public_feed
            ON osint.community_posts (created_at DESC, id)
            WHERE post_type = 'thread' AND moderation_status = 'visible';

        CREATE INDEX ix_community_posts_thread_comments
            ON osint.community_posts (parent_post_id, created_at, id)
            WHERE post_type = 'comment' AND moderation_status = 'visible';

        CREATE INDEX ix_community_posts_duplicate_window
            ON osint.community_posts (author_token_hash, content_sha256, created_at DESC);

        CREATE TABLE osint.community_reports (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            post_id uuid NOT NULL
                REFERENCES osint.community_posts(id) ON DELETE CASCADE,
            reporter_token_hash bytea NOT NULL
                CHECK (octet_length(reporter_token_hash) = 32),
            reason varchar(32) NOT NULL
                CHECK (reason IN ('spam', 'harassment', 'illegal', 'privacy', 'other')),
            details varchar(1000),
            status varchar(16) NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'reviewing', 'resolved', 'dismissed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (post_id, reporter_token_hash)
        );

        CREATE INDEX ix_community_reports_queue
            ON osint.community_reports (created_at, id)
            WHERE status IN ('open', 'reviewing');

        CREATE TABLE osint.feedback_submissions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            submitter_token_hash bytea NOT NULL
                CHECK (octet_length(submitter_token_hash) = 32),
            category varchar(16) NOT NULL
                CHECK (category IN ('bug', 'idea', 'general')),
            message varchar(8000) NOT NULL
                CHECK (length(btrim(message)) BETWEEN 1 AND 8000),
            page_path varchar(500),
            status varchar(16) NOT NULL DEFAULT 'new'
                CHECK (status IN ('new', 'reviewing', 'resolved', 'closed')),
            created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE INDEX ix_feedback_submissions_queue
            ON osint.feedback_submissions (created_at, id)
            WHERE status IN ('new', 'reviewing');

        -- Anonymous endpoints are mediated by the API; these tables expose no
        -- direct client/database credentials and contain no raw IP addresses.
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON osint.community_posts,
               osint.community_reports,
               osint.feedback_submissions
            TO satory_app;
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "Community posts, reports, and feedback are user-submitted records. "
        "Back up and review retention before removing them; use a reviewed forward migration."
    )
