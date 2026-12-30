"""Add provider identifiers and dimensions to statistical observations.

Revision ID: 0013_statistical_dimensions
Revises: 0012_event_version_metadata
"""

from alembic import op

revision = "0013_statistical_dimensions"
down_revision = "0012_event_version_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE osint.datasets
            ADD COLUMN external_code text;

        CREATE UNIQUE INDEX uq_datasets_source_external_code
            ON osint.datasets (source_id, external_code)
            WHERE external_code IS NOT NULL;

        ALTER TABLE osint.observations
            ADD COLUMN external_key text,
            ADD COLUMN metadata jsonb NOT NULL DEFAULT '{}'::jsonb;

        CREATE UNIQUE INDEX uq_observations_version_external_key
            ON osint.observations (dataset_version_id, external_key)
            WHERE external_key IS NOT NULL;

        CREATE TABLE osint.observation_dimensions (
            observation_id uuid NOT NULL
                REFERENCES osint.observations(id) ON DELETE CASCADE,
            dimension_code varchar(80) NOT NULL,
            dimension_value varchar(255) NOT NULL,
            dimension_label text,
            PRIMARY KEY (observation_id, dimension_code)
        );

        CREATE INDEX ix_observation_dimensions_value
            ON osint.observation_dimensions (dimension_code, dimension_value);

        CREATE UNIQUE INDEX uq_places_country_code
            ON osint.places (country_code)
            WHERE place_type = 'country' AND country_code IS NOT NULL;

        GRANT SELECT, INSERT, UPDATE ON
            osint.datasets,
            osint.dataset_versions,
            osint.indicators,
            osint.observations,
            osint.observation_dimensions,
            osint.places
        TO satory_worker;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        REVOKE SELECT, INSERT, UPDATE ON
            osint.datasets,
            osint.dataset_versions,
            osint.indicators,
            osint.observations,
            osint.observation_dimensions,
            osint.places
        FROM satory_worker;

        DROP INDEX IF EXISTS osint.uq_places_country_code;
        DROP INDEX IF EXISTS osint.ix_observation_dimensions_value;
        DROP TABLE IF EXISTS osint.observation_dimensions;
        DROP INDEX IF EXISTS osint.uq_observations_version_external_key;
        ALTER TABLE osint.observations
            DROP COLUMN IF EXISTS metadata,
            DROP COLUMN IF EXISTS external_key;
        DROP INDEX IF EXISTS osint.uq_datasets_source_external_code;
        ALTER TABLE osint.datasets DROP COLUMN IF EXISTS external_code;
        """
    )
