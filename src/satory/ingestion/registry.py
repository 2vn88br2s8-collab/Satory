import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text

from satory.ingestion.content_policy import normalize_content_hosts


@dataclass(frozen=True, slots=True)
class CandidateSource:
    source_id: UUID
    endpoint_id: UUID


class SourceRegistryRepository:
    """Administrative source onboarding with explicit policy review before activation."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add_candidate(
        self,
        *,
        name: str,
        source_type: str,
        endpoint_url: str,
        access_method: str,
        feed_format: str,
        poll_seconds: int,
        country_code: str | None = None,
        language: str | None = None,
    ) -> CandidateSource:
        if not endpoint_url.startswith("https://"):
            raise ValueError("Source endpoint must use HTTPS")
        if access_method not in {"rss", "atom", "rest"}:
            raise ValueError("Unsupported source access method")
        if access_method in {"rss", "atom"} and feed_format not in {"rss", "atom", "xml"}:
            raise ValueError("RSS/Atom access requires an XML feed format")
        if access_method == "rest" and feed_format not in {
            "geojson", "firms_csv", "worldbank_json", "eurostat_jsonstat",
            "undata_sdmx_csv", "oecd_sdmx_csv", "fred_v2_release_json", "ckan_catalog_json"
        }:
            raise ValueError("REST access requires a supported JSON, GeoJSON or CSV format")
        if poll_seconds < 60:
            raise ValueError("Poll interval must be at least 60 seconds")
        if country_code is not None and len(country_code) != 2:
            raise ValueError("Country code must be a two-letter ISO code")

        with self._engine.begin() as connection:
            source_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.sources (
                        name, source_type, status, country_code,
                        default_language, expected_interval
                    )
                    VALUES (
                        :name, :source_type, 'candidate', :country_code,
                        :language, (:poll_seconds * interval '1 second')
                    )
                    RETURNING id
                    """
                ),
                {
                    "name": name,
                    "source_type": source_type,
                    "country_code": country_code.upper() if country_code else None,
                    "language": language,
                    "poll_seconds": poll_seconds,
                },
            ).scalar_one()
            endpoint_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.source_endpoints (
                        source_id, endpoint_url, access_method, format,
                        poll_interval, is_enabled
                    )
                    VALUES (
                        :source_id, :endpoint_url, :access_method, :feed_format,
                        (:poll_seconds * interval '1 second'), false
                    )
                    RETURNING id
                    """
                ),
                {
                    "source_id": source_id,
                    "endpoint_url": endpoint_url,
                    "access_method": access_method,
                    "feed_format": feed_format,
                    "poll_seconds": poll_seconds,
                },
            ).scalar_one()
        return CandidateSource(source_id=source_id, endpoint_id=endpoint_id)

    def approve(
        self,
        source_id: UUID,
        *,
        terms_url: str,
        robots_policy: str,
        allow_raw_feed_storage: bool,
        max_retention_days: int = 365,
        license_id: UUID | None = None,
        allow_full_text_storage: bool = False,
        allowed_content_hosts: tuple[str, ...] | list[str] = (),
    ) -> None:
        if not terms_url.startswith("https://"):
            raise ValueError("Terms or license URL must use HTTPS")
        if robots_policy not in {"allow", "not_applicable"}:
            raise ValueError("robots_policy must be 'allow' or 'not_applicable'")
        if not allow_raw_feed_storage:
            raise ValueError("Raw feed storage must be explicitly approved")
        if not 1 <= max_retention_days <= 3650:
            raise ValueError("Retention must be between 1 and 3650 days")

        approved_hosts = normalize_content_hosts(allowed_content_hosts)
        if allow_full_text_storage and not approved_hosts:
            raise ValueError("Full-text storage requires at least one exact approved content host")
        if not allow_full_text_storage and approved_hosts:
            raise ValueError("Content hosts cannot be approved while full-text storage is disabled")

        retention_policy = {
            "allow_raw_feed_storage": True,
            "allow_full_text_storage": allow_full_text_storage,
            "allowed_content_hosts": list(approved_hosts),
            "max_retention_days": max_retention_days,
        }
        redistribution_policy = {
            "republish_full_text": False,
            "republish_summary": False,
            "link_to_source": True,
        }
        with self._engine.begin() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM osint.sources WHERE id = :source_id"),
                {"source_id": source_id},
            ).first()
            if exists is None:
                raise LookupError("Source was not found")

            connection.execute(
                text(
                    """
                    UPDATE osint.source_policy_versions
                    SET valid_to = now(), recorded_to = now()
                    WHERE source_id = :source_id
                      AND valid_to IS NULL
                      AND recorded_to IS NULL
                    """
                ),
                {"source_id": source_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO osint.source_policy_versions (
                        source_id, license_id, terms_url, retention_policy,
                        redistribution_policy, robots_policy, reviewed_at, valid_from
                    )
                    VALUES (
                        :source_id, :license_id, :terms_url,
                        CAST(:retention_policy AS jsonb),
                        CAST(:redistribution_policy AS jsonb),
                        :robots_policy, now(), now()
                    )
                    """
                ),
                {
                    "source_id": source_id,
                    "license_id": license_id,
                    "terms_url": terms_url,
                    "retention_policy": json.dumps(retention_policy),
                    "redistribution_policy": json.dumps(redistribution_policy),
                    "robots_policy": robots_policy,
                },
            )
            connection.execute(
                text(
                    """
                    UPDATE osint.sources
                    SET status = 'active',
                        license_id = COALESCE(:license_id, license_id)
                    WHERE id = :source_id
                    """
                ),
                {"source_id": source_id, "license_id": license_id},
            )
            enabled = connection.execute(
                text(
                    """
                    UPDATE osint.source_endpoints
                    SET is_enabled = true
                    WHERE source_id = :source_id
                    """
                ),
                {"source_id": source_id},
            )
            if enabled.rowcount == 0:
                raise ValueError("Source has no endpoints to activate")
