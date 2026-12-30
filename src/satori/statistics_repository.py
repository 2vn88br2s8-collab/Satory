"""Persistence for immutable statistical dataset snapshots and observations."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from satori.eurostat import EurostatResult
from satori.ingestion.repository import SourceEndpoint
from satori.statistics import WorldBankResult
from satori.undata import UNDataResult


@dataclass(frozen=True, slots=True)
class StatisticsPersistSummary:
    dataset_id: UUID
    dataset_version_id: UUID
    observations_saved: int
    duplicate_snapshot: bool


def _period_datetime(value, *, end_of_period: bool = False) -> datetime | None:
    if value is None:
        return None
    boundary = time.max if end_of_period else time.min
    return datetime.combine(value, boundary, tzinfo=UTC)


def _published_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed_date = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None
    return _period_datetime(parsed_date)


def _numeric_storage(value: Decimal | None) -> tuple[Decimal | None, str | None, str | None]:
    if value is None:
        return None, None, json.dumps({"missing": True})
    parts = value.as_tuple()
    decimal_places = max(0, -parts.exponent)
    integer_digits = max(0, len(parts.digits) + parts.exponent)
    if decimal_places <= 8 and integer_digits <= 16:
        return value, None, None
    return None, str(value), None


def _quality_flag(status: str | None) -> str:
    normalized = (status or "").strip().upper()
    if normalized == "F":
        return "forecast"
    if normalized == "E":
        return "estimated"
    if normalized == "P":
        return "provisional"
    return "unknown"


class PostgresStatisticsRepository:
    """Persists World Bank results only under a current, reviewed source policy."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def assert_raw_storage_allowed(self, endpoint: SourceEndpoint) -> None:
        """Fail before a provider fetch or object-store write unless policy is current."""
        if endpoint.policy_version_id is None:
            raise PermissionError("Statistical source has no reviewed policy version")
        with self._engine.connect() as connection:
            approved = connection.execute(
                text(
                    """
                    SELECT 1
                    FROM osint.source_policy_versions AS spv
                    JOIN osint.sources AS source ON source.id = spv.source_id
                    WHERE spv.id = :policy_version_id
                      AND spv.source_id = :source_id
                      AND source.status = 'active'
                      AND spv.reviewed_at IS NOT NULL
                      AND spv.recorded_to IS NULL
                      AND spv.valid_from <= now()
                      AND (spv.valid_to IS NULL OR spv.valid_to > now())
                      AND spv.robots_policy IN ('allow', 'not_applicable')
                      AND spv.retention_policy->>'allow_raw_feed_storage' = 'true'
                    """
                ),
                {
                    "policy_version_id": endpoint.policy_version_id,
                    "source_id": endpoint.source_id,
                },
            ).scalar_one_or_none()
        if approved is None:
            raise PermissionError(
                "Statistical source policy does not permit raw storage or is no longer current"
            )

    def persist_world_bank_result(
        self,
        endpoint: SourceEndpoint,
        fetch_run_id: UUID,
        result: WorldBankResult,
        *,
        raw_payload: bytes,
        storage_uri: str,
    ) -> StatisticsPersistSummary:
        if endpoint.policy_version_id is None:
            raise PermissionError("Statistical source has no reviewed policy version")
        if not raw_payload:
            raise ValueError("Statistical raw payload cannot be empty")

        digest = hashlib.sha256(raw_payload).digest()
        config = endpoint.config
        dataset_external_code = str(config.get("dataset_external_code") or "WDI")
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", dataset_external_code):
            raise ValueError("Dataset external code contains invalid characters")
        dataset_name = str(config.get("dataset_name") or "World Development Indicators")
        published_at = _published_datetime(result.provider_metadata.get("lastupdated"))
        version_label = (
            str(result.provider_metadata.get("lastupdated"))
            if result.provider_metadata.get("lastupdated")
            else result.fetched_at.isoformat()
        )

        with self._engine.begin() as connection:
            policy = connection.execute(
                text(
                    """
                    SELECT
                        spv.id,
                        spv.license_id,
                        spv.redistribution_policy,
                        spv.retention_policy
                    FROM osint.source_policy_versions AS spv
                    JOIN osint.sources AS source ON source.id = spv.source_id
                    WHERE spv.id = :policy_version_id
                      AND spv.source_id = :source_id
                      AND source.status = 'active'
                      AND spv.reviewed_at IS NOT NULL
                      AND spv.recorded_to IS NULL
                      AND spv.valid_from <= now()
                      AND (spv.valid_to IS NULL OR spv.valid_to > now())
                      AND spv.robots_policy IN ('allow', 'not_applicable')
                      AND spv.retention_policy->>'allow_raw_feed_storage' = 'true'
                    """,
                ),
                {
                    "policy_version_id": endpoint.policy_version_id,
                    "source_id": endpoint.source_id,
                },
            ).mappings().first()
            if policy is None:
                raise PermissionError("Statistical source policy is no longer current and approved")

            dataset_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.datasets (
                        source_id, external_code, name, description, publisher,
                        dataset_type, license_id
                    )
                    VALUES (
                        :source_id, :external_code, :name, :description,
                        'World Bank', 'time_series', :license_id
                    )
                    ON CONFLICT (source_id, external_code)
                        WHERE external_code IS NOT NULL
                    DO UPDATE SET
                        name = EXCLUDED.name,
                        description = EXCLUDED.description,
                        license_id = COALESCE(EXCLUDED.license_id, datasets.license_id)
                    RETURNING id
                    """
                ),
                {
                    "source_id": endpoint.source_id,
                    "external_code": dataset_external_code,
                    "name": dataset_name,
                    "description": "World Bank Indicators API v2 time-series observations.",
                    "license_id": policy["license_id"],
                },
            ).scalar_one()

            existing_version = connection.execute(
                text(
                    """
                    SELECT id
                    FROM osint.dataset_versions
                    WHERE dataset_id = :dataset_id AND content_hash = :content_hash
                    """
                ),
                {"dataset_id": dataset_id, "content_hash": digest},
            ).scalar_one_or_none()
            if existing_version is not None:
                return StatisticsPersistSummary(
                    dataset_id=dataset_id,
                    dataset_version_id=existing_version,
                    observations_saved=0,
                    duplicate_snapshot=True,
                )

            raw_object_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.raw_objects (
                        source_id, fetch_run_id, external_id, canonical_url, storage_uri,
                        media_type, byte_size, sha256, fetched_at, published_at,
                        content_language, retention_until, metadata
                    )
                    VALUES (
                        :source_id, :fetch_run_id, :external_id, :canonical_url,
                        :storage_uri, 'application/json', :byte_size, :sha256,
                        :fetched_at, :published_at, 'en', :retention_until,
                        CAST(:metadata AS jsonb)
                    )
                    RETURNING id
                    """
                ),
                {
                    "source_id": endpoint.source_id,
                    "fetch_run_id": fetch_run_id,
                    "external_id": f"{dataset_external_code}:{result.country_selector}",
                    "canonical_url": endpoint.url,
                    "storage_uri": storage_uri,
                    "byte_size": len(raw_payload),
                    "sha256": digest,
                    "fetched_at": result.fetched_at,
                    "published_at": published_at,
                    "retention_until": result.fetched_at
                    + timedelta(days=endpoint.max_retention_days),
                    "metadata": json.dumps(
                        {
                            "provider": "World Bank",
                            "dataset_external_code": dataset_external_code,
                            "country_selector": result.country_selector,
                            "indicator_codes": result.indicator_codes,
                            "page_count": len(result.raw_pages),
                            "source_policy_version_id": str(policy["id"]),
                        }
                    ),
                },
            ).scalar_one()

            schema_definition = {
                "provider": "World Bank Indicators API v2",
                "country_selector": result.country_selector,
                "indicator_codes": result.indicator_codes,
                "pagination": result.pagination,
                "provider_metadata": result.provider_metadata,
                "dimensions": ["COUNTRY_CODE", "COUNTRY_ISO3", "PERIOD"],
                "source_policy_version_id": str(policy["id"]),
                "redistribution_policy": policy["redistribution_policy"],
            }
            dataset_version_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.dataset_versions (
                        dataset_id, version_label, raw_object_id, published_at,
                        retrieved_at, schema_definition, content_hash
                    )
                    VALUES (
                        :dataset_id, :version_label, :raw_object_id, :published_at,
                        :retrieved_at, CAST(:schema_definition AS jsonb), :content_hash
                    )
                    RETURNING id
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "version_label": version_label,
                    "raw_object_id": raw_object_id,
                    "published_at": published_at,
                    "retrieved_at": result.fetched_at,
                    "schema_definition": json.dumps(schema_definition),
                    "content_hash": digest,
                },
            ).scalar_one()

            indicator_ids: dict[str, UUID] = {}
            for observation in result.observations:
                if observation.indicator_code in indicator_ids:
                    continue
                indicator_ids[observation.indicator_code] = connection.execute(
                    text(
                        """
                        INSERT INTO osint.indicators (
                            code, name, domain, default_unit
                        )
                        VALUES (:code, :name, 'statistics', :unit)
                        ON CONFLICT (code) DO UPDATE SET
                            name = EXCLUDED.name,
                            default_unit = COALESCE(
                                EXCLUDED.default_unit, indicators.default_unit
                            )
                        RETURNING id
                        """
                    ),
                    {
                        "code": f"WB:{observation.indicator_code}",
                        "name": observation.indicator_name or observation.indicator_code,
                        "unit": observation.unit,
                    },
                ).scalar_one()

            place_ids: dict[str, UUID] = {}
            for observation in result.observations:
                country_code = (observation.country_code or "").upper()
                if not re.fullmatch(r"[A-Z]{2}", country_code) or country_code in place_ids:
                    continue
                place_ids[country_code] = connection.execute(
                    text(
                        """
                        INSERT INTO osint.places (place_type, canonical_name, country_code)
                        VALUES ('country', :canonical_name, :country_code)
                        ON CONFLICT (country_code)
                            WHERE place_type = 'country' AND country_code IS NOT NULL
                        DO UPDATE SET
                            canonical_name = EXCLUDED.canonical_name,
                            updated_at = now()
                        RETURNING id
                        """
                    ),
                    {
                        "canonical_name": observation.country_name or country_code,
                        "country_code": country_code,
                    },
                ).scalar_one()

            observation_rows: list[dict[str, object]] = []
            dimension_rows: list[dict[str, object]] = []
            seen_keys: set[str] = set()
            for observation in result.observations:
                external_key = hashlib.sha256(
                    "|".join(
                        (
                            observation.country_code or "",
                            observation.country_iso3 or "",
                            observation.indicator_code,
                            observation.period_label,
                        )
                    ).encode("utf-8")
                ).hexdigest()
                if external_key in seen_keys:
                    continue
                seen_keys.add(external_key)
                observation_id = uuid4()
                value_numeric, value_text, value_json = _numeric_storage(observation.value)
                observation_rows.append(
                    {
                        "id": observation_id,
                        "dataset_version_id": dataset_version_id,
                        "indicator_id": indicator_ids[observation.indicator_code],
                        "place_id": place_ids.get((observation.country_code or "").upper()),
                        "period_start": _period_datetime(observation.period_start),
                        "period_end": _period_datetime(observation.period_end, end_of_period=True),
                        "published_at": published_at,
                        "value_numeric": value_numeric,
                        "value_text": value_text,
                        "value_json": value_json,
                        "unit": observation.unit,
                        "quality_flag": _quality_flag(observation.observation_status),
                        "external_key": external_key,
                        "metadata": json.dumps(
                            {
                                "provider": "World Bank",
                                "country_name": observation.country_name,
                                "country_iso3": observation.country_iso3,
                                "period_label": observation.period_label,
                                "observation_status": observation.observation_status,
                                "decimal_places": observation.decimal_places,
                                "footnote": observation.footnote,
                                "source_policy_version_id": str(policy["id"]),
                            }
                        ),
                    }
                )
                for code, value, label in (
                    ("COUNTRY_CODE", observation.country_code, observation.country_name),
                    ("COUNTRY_ISO3", observation.country_iso3, observation.country_name),
                    ("PERIOD", observation.period_label, observation.period_label),
                ):
                    if value:
                        dimension_rows.append(
                            {
                                "observation_id": observation_id,
                                "dimension_code": code,
                                "dimension_value": value,
                                "dimension_label": label,
                            }
                        )

            if observation_rows:
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.observations (
                            id, dataset_version_id, indicator_id, place_id,
                            period_start, period_end, published_at, value_numeric,
                            value_text, value_json, unit, quality_flag, external_key, metadata
                        )
                        VALUES (
                            :id, :dataset_version_id, :indicator_id, :place_id,
                            :period_start, :period_end, :published_at, :value_numeric,
                            :value_text, CAST(:value_json AS jsonb), :unit,
                            :quality_flag, :external_key, CAST(:metadata AS jsonb)
                        )
                        """
                    ),
                    observation_rows,
                )
            if dimension_rows:
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.observation_dimensions (
                            observation_id, dimension_code, dimension_value, dimension_label
                        )
                        VALUES (
                            :observation_id, :dimension_code, :dimension_value, :dimension_label
                        )
                        """
                    ),
                    dimension_rows,
                )

        return StatisticsPersistSummary(
            dataset_id=dataset_id,
            dataset_version_id=dataset_version_id,
            observations_saved=len(observation_rows),
            duplicate_snapshot=False,
        )

    def persist_eurostat_result(
        self,
        endpoint: SourceEndpoint,
        fetch_run_id: UUID,
        result: EurostatResult,
        *,
        storage_uri: str,
    ) -> StatisticsPersistSummary:
        if endpoint.policy_version_id is None:
            raise PermissionError("Statistical source has no reviewed policy version")
        if not result.raw_payload:
            raise ValueError("Eurostat raw payload cannot be empty")

        digest = hashlib.sha256(result.raw_payload).digest()
        dataset_external_code = result.dataset_code
        dataset_name = str(
            result.provider_metadata.get("label") or result.dataset_code
        )
        published_at = None
        updated = result.provider_metadata.get("updated")
        if isinstance(updated, str):
            try:
                published_at = datetime.fromisoformat(
                    updated.replace("Z", "+00:00")
                )
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=UTC)
                published_at = published_at.astimezone(UTC)
            except ValueError:
                published_at = None
        version_label = (
            str(updated) if updated else result.fetched_at.isoformat()
        )

        with self._engine.begin() as connection:
            policy = connection.execute(
                text(
                    """
                    SELECT spv.id, spv.license_id, spv.redistribution_policy
                    FROM osint.source_policy_versions AS spv
                    JOIN osint.sources AS source ON source.id = spv.source_id
                    WHERE spv.id = :policy_version_id
                      AND spv.source_id = :source_id
                      AND source.status = 'active'
                      AND spv.reviewed_at IS NOT NULL
                      AND spv.recorded_to IS NULL
                      AND spv.valid_from <= now()
                      AND (spv.valid_to IS NULL OR spv.valid_to > now())
                      AND spv.robots_policy IN ('allow', 'not_applicable')
                      AND spv.retention_policy->>'allow_raw_feed_storage' = 'true'
                    """,
                ),
                {
                    "policy_version_id": endpoint.policy_version_id,
                    "source_id": endpoint.source_id,
                },
            ).mappings().first()
            if policy is None:
                raise PermissionError("Eurostat source policy is no longer current and approved")

            dataset_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.datasets (
                        source_id, external_code, name, description, publisher,
                        dataset_type, license_id
                    )
                    VALUES (
                        :source_id, :external_code, :name, :description,
                        'Eurostat', 'time_series', :license_id
                    )
                    ON CONFLICT (source_id, external_code)
                        WHERE external_code IS NOT NULL
                    DO UPDATE SET
                        name = EXCLUDED.name,
                        description = EXCLUDED.description,
                        license_id = COALESCE(EXCLUDED.license_id, datasets.license_id)
                    RETURNING id
                    """
                ),
                {
                    "source_id": endpoint.source_id,
                    "external_code": dataset_external_code,
                    "name": dataset_name,
                    "description": (
                        f"Eurostat Statistics API JSON-stat 2.0 dataset "
                        f"{dataset_external_code}."
                    ),
                    "license_id": policy["license_id"],
                },
            ).scalar_one()

            existing_version = connection.execute(
                text(
                    """
                    SELECT id
                    FROM osint.dataset_versions
                    WHERE dataset_id = :dataset_id AND content_hash = :content_hash
                    """
                ),
                {"dataset_id": dataset_id, "content_hash": digest},
            ).scalar_one_or_none()
            if existing_version is not None:
                return StatisticsPersistSummary(
                    dataset_id=dataset_id,
                    dataset_version_id=existing_version,
                    observations_saved=0,
                    duplicate_snapshot=True,
                )

            raw_object_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.raw_objects (
                        source_id, fetch_run_id, external_id, canonical_url, storage_uri,
                        media_type, byte_size, sha256, fetched_at, published_at,
                        content_language, retention_until, metadata
                    )
                    VALUES (
                        :source_id, :fetch_run_id, :external_id, :canonical_url,
                        :storage_uri, 'application/json-stat+json', :byte_size, :sha256,
                        :fetched_at, :published_at, :language, :retention_until,
                        CAST(:metadata AS jsonb)
                    )
                    RETURNING id
                    """
                ),
                {
                    "source_id": endpoint.source_id,
                    "fetch_run_id": fetch_run_id,
                    "external_id": f"EUROSTAT:{dataset_external_code}",
                    "canonical_url": endpoint.url,
                    "storage_uri": storage_uri,
                    "byte_size": len(result.raw_payload),
                    "sha256": digest,
                    "fetched_at": result.fetched_at,
                    "published_at": published_at,
                    "language": str(endpoint.config.get("language") or "en").lower(),
                    "retention_until": result.fetched_at
                    + timedelta(days=endpoint.max_retention_days),
                    "metadata": json.dumps(
                        {
                            "provider": "Eurostat",
                            "dataset_code": dataset_external_code,
                            "filters": result.filters,
                            "source_policy_version_id": str(policy["id"]),
                        }
                    ),
                },
            ).scalar_one()

            schema_definition = {
                "provider": "Eurostat Statistics API",
                "format": "JSON-stat 2.0",
                "dataset_code": dataset_external_code,
                "filters": result.filters,
                "provider_metadata": result.provider_metadata,
                "dimensions": result.provider_metadata.get("dimension_ids", []),
                "source_policy_version_id": str(policy["id"]),
                "redistribution_policy": policy["redistribution_policy"],
            }
            dataset_version_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.dataset_versions (
                        dataset_id, version_label, raw_object_id, published_at,
                        retrieved_at, schema_definition, content_hash
                    )
                    VALUES (
                        :dataset_id, :version_label, :raw_object_id, :published_at,
                        :retrieved_at, CAST(:schema_definition AS jsonb), :content_hash
                    )
                    RETURNING id
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "version_label": version_label,
                    "raw_object_id": raw_object_id,
                    "published_at": published_at,
                    "retrieved_at": result.fetched_at,
                    "schema_definition": json.dumps(schema_definition),
                    "content_hash": digest,
                },
            ).scalar_one()

            indicator_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.indicators (code, name, domain)
                    VALUES (:code, :name, 'statistics')
                    ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name
                    RETURNING id
                    """
                ),
                {
                    "code": f"EUROSTAT:{dataset_external_code}",
                    "name": dataset_name,
                },
            ).scalar_one()

            place_ids: dict[str, UUID] = {}
            for observation in result.observations:
                country_code = (observation.country_code or "").upper()
                if not re.fullmatch(r"[A-Z]{2}", country_code) or country_code in place_ids:
                    continue
                place_ids[country_code] = connection.execute(
                    text(
                        """
                        INSERT INTO osint.places (place_type, canonical_name, country_code)
                        VALUES ('country', :canonical_name, :country_code)
                        ON CONFLICT (country_code)
                            WHERE place_type = 'country' AND country_code IS NOT NULL
                        DO UPDATE SET
                            canonical_name = EXCLUDED.canonical_name,
                            updated_at = now()
                        RETURNING id
                        """
                    ),
                    {
                        "canonical_name": observation.country_name or country_code,
                        "country_code": country_code,
                    },
                ).scalar_one()

            observation_rows: list[dict[str, object]] = []
            dimension_rows: list[dict[str, object]] = []
            seen_keys: set[str] = set()
            for observation in result.observations:
                external_key = hashlib.sha256(
                    "|".join(
                        f"{dimension.code}={dimension.value}"
                        for dimension in observation.dimensions
                    ).encode("utf-8")
                ).hexdigest()
                if external_key in seen_keys:
                    continue
                seen_keys.add(external_key)
                observation_id = uuid4()
                value_numeric, value_text, value_json = _numeric_storage(observation.value)
                status = (observation.status or "").lower()
                quality_flag = (
                    "provisional" if "p" in status
                    else "estimated" if "e" in status
                    else "confidential" if "c" in status
                    else "low_reliability" if "u" in status
                    else "missing" if "m" in status
                    else "unknown"
                )
                observation_rows.append(
                    {
                        "id": observation_id,
                        "dataset_version_id": dataset_version_id,
                        "indicator_id": indicator_id,
                        "place_id": place_ids.get((observation.country_code or "").upper()),
                        "period_start": _period_datetime(observation.period_start),
                        "period_end": _period_datetime(
                            observation.period_end, end_of_period=True
                        ),
                        "published_at": published_at,
                        "value_numeric": value_numeric,
                        "value_text": value_text,
                        "value_json": value_json,
                        "unit": observation.unit,
                        "quality_flag": quality_flag,
                        "external_key": external_key,
                        "metadata": json.dumps(
                            {
                                "provider": "Eurostat",
                                "dataset_code": dataset_external_code,
                                "country_code": observation.country_code,
                                "country_name": observation.country_name,
                                "period_label": observation.period_label,
                                "status": observation.status,
                                "dimensions": [
                                    {
                                        "code": dimension.code,
                                        "value": dimension.value,
                                        "label": dimension.label,
                                    }
                                    for dimension in observation.dimensions
                                ],
                                "source_policy_version_id": str(policy["id"]),
                            }
                        ),
                    }
                )
                for dimension in observation.dimensions:
                    dimension_rows.append(
                        {
                            "observation_id": observation_id,
                            "dimension_code": dimension.code,
                            "dimension_value": dimension.value,
                            "dimension_label": dimension.label,
                        }
                    )

            if observation_rows:
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.observations (
                            id, dataset_version_id, indicator_id, place_id,
                            period_start, period_end, published_at, value_numeric,
                            value_text, value_json, unit, quality_flag, external_key, metadata
                        )
                        VALUES (
                            :id, :dataset_version_id, :indicator_id, :place_id,
                            :period_start, :period_end, :published_at, :value_numeric,
                            :value_text, CAST(:value_json AS jsonb), :unit,
                            :quality_flag, :external_key, CAST(:metadata AS jsonb)
                        )
                        """
                    ),
                    observation_rows,
                )
            if dimension_rows:
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.observation_dimensions (
                            observation_id, dimension_code, dimension_value, dimension_label
                        )
                        VALUES (
                            :observation_id, :dimension_code, :dimension_value, :dimension_label
                        )
                        """
                    ),
                    dimension_rows,
                )

        return StatisticsPersistSummary(
            dataset_id=dataset_id,
            dataset_version_id=dataset_version_id,
            observations_saved=len(observation_rows),
            duplicate_snapshot=False,
        )

    def persist_undata_result(
        self,
        endpoint: SourceEndpoint,
        fetch_run_id: UUID,
        result: UNDataResult,
        *,
        storage_uri: str,
    ) -> StatisticsPersistSummary:
        if endpoint.policy_version_id is None:
            raise PermissionError("Statistical source has no reviewed policy version")
        if not result.raw_payload:
            raise ValueError("UNdata raw payload cannot be empty")

        digest = hashlib.sha256(result.raw_payload).digest()
        provider = str(result.provider_metadata.get("provider") or "UNdata")
        publisher = {
            "OECD": "Organisation for Economic Co-operation and Development",
            "FRED": "Federal Reserve Bank of St. Louis",
            "IMF": "International Monetary Fund",
            "ILOSTAT": "International Labour Organization",
            "FAOSTAT": "Food and Agriculture Organization of the United Nations",
        }.get(provider, "United Nations Statistics Division")
        media_type = (
            "application/x-ndjson" if provider == "FRED"
            else "application/json" if provider == "IMF"
            else "text/csv"
        )
        provider_format = (
            str(result.provider_metadata.get("format") or "FRED API v2 JSON")
            if provider == "FRED"
            else str(result.provider_metadata.get("format") or "IMF SDMX 3.0 JSON")
            if provider == "IMF"
            else "FAOSTAT API CSV" if provider == "FAOSTAT"
            else "SDMX CSV"
        )
        dataset_external_code = (
            f"{result.provider_metadata.get('agency', 'IMF')}:"
            f"{result.dataflow_id}"
            if provider == "IMF"
            else result.dataflow_id
        )
        dataset_name = str(
            endpoint.config.get("dataset_name")
            or result.provider_metadata.get("release_name")
            or result.dataflow_id
        )
        version_label = result.fetched_at.isoformat()

        with self._engine.begin() as connection:
            policy = connection.execute(
                text(
                    """
                    SELECT spv.id, spv.license_id, spv.redistribution_policy
                    FROM osint.source_policy_versions AS spv
                    JOIN osint.sources AS source ON source.id = spv.source_id
                    WHERE spv.id = :policy_version_id
                      AND spv.source_id = :source_id
                      AND source.status = 'active'
                      AND spv.reviewed_at IS NOT NULL
                      AND spv.recorded_to IS NULL
                      AND spv.valid_from <= now()
                      AND (spv.valid_to IS NULL OR spv.valid_to > now())
                      AND spv.robots_policy IN ('allow', 'not_applicable')
                      AND spv.retention_policy->>'allow_raw_feed_storage' = 'true'
                    """,
                ),
                {
                    "policy_version_id": endpoint.policy_version_id,
                    "source_id": endpoint.source_id,
                },
            ).mappings().first()
            if policy is None:
                raise PermissionError("SDMX source policy is no longer current and approved")

            dataset_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.datasets (
                        source_id, external_code, name, description, publisher,
                        dataset_type, license_id
                    )
                    VALUES (
                        :source_id, :external_code, :name, :description,
                        :publisher, 'time_series', :license_id
                    )
                    ON CONFLICT (source_id, external_code)
                        WHERE external_code IS NOT NULL
                    DO UPDATE SET
                        name = EXCLUDED.name,
                        description = EXCLUDED.description,
                        license_id = COALESCE(EXCLUDED.license_id, datasets.license_id)
                    RETURNING id
                    """
                ),
                {
                    "source_id": endpoint.source_id,
                    "external_code": dataset_external_code,
                    "name": dataset_name,
                    "description": f"{provider} SDMX dataflow {dataset_external_code}.",
                    "publisher": publisher,
                    "license_id": policy["license_id"],
                },
            ).scalar_one()

            existing_version = connection.execute(
                text(
                    """
                    SELECT id
                    FROM osint.dataset_versions
                    WHERE dataset_id = :dataset_id AND content_hash = :content_hash
                    """
                ),
                {"dataset_id": dataset_id, "content_hash": digest},
            ).scalar_one_or_none()
            if existing_version is not None:
                return StatisticsPersistSummary(
                    dataset_id=dataset_id,
                    dataset_version_id=existing_version,
                    observations_saved=0,
                    duplicate_snapshot=True,
                )

            raw_object_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.raw_objects (
                        source_id, fetch_run_id, external_id, canonical_url, storage_uri,
                        media_type, byte_size, sha256, fetched_at, published_at,
                        content_language, retention_until, metadata
                    )
                    VALUES (
                        :source_id, :fetch_run_id, :external_id, :canonical_url,
                        :storage_uri, :media_type, :byte_size, :sha256,
                        :fetched_at, NULL, 'en', :retention_until,
                        CAST(:metadata AS jsonb)
                    )
                    RETURNING id
                    """
                ),
                {
                    "source_id": endpoint.source_id,
                    "fetch_run_id": fetch_run_id,
                    "external_id": f"{provider.upper()}:{dataset_external_code}",
                    "canonical_url": endpoint.url,
                    "storage_uri": storage_uri,
                    "media_type": media_type,
                    "byte_size": len(result.raw_payload),
                    "sha256": digest,
                    "fetched_at": result.fetched_at,
                    "retention_until": result.fetched_at
                    + timedelta(days=endpoint.max_retention_days),
                    "metadata": json.dumps(
                        {
                            "provider": provider,
                            "dataflow_id": dataset_external_code,
                            "series_key": result.series_key,
                            "filters": result.filters,
                            "source_policy_version_id": str(policy["id"]),
                        }
                    ),
                },
            ).scalar_one()

            schema_definition = {
                "provider": f"{provider} SDMX REST",
                "format": provider_format,
                "dataflow_id": dataset_external_code,
                "series_key": result.series_key,
                "filters": result.filters,
                "provider_metadata": result.provider_metadata,
                "dimensions": result.provider_metadata.get(
                    "dimensions", result.provider_metadata.get("headers", [])
                ),
                "source_policy_version_id": str(policy["id"]),
                "redistribution_policy": policy["redistribution_policy"],
            }
            dataset_version_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.dataset_versions (
                        dataset_id, version_label, raw_object_id, published_at,
                        retrieved_at, schema_definition, content_hash
                    )
                    VALUES (
                        :dataset_id, :version_label, :raw_object_id, NULL,
                        :retrieved_at, CAST(:schema_definition AS jsonb), :content_hash
                    )
                    RETURNING id
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "version_label": version_label,
                    "raw_object_id": raw_object_id,
                    "retrieved_at": result.fetched_at,
                    "schema_definition": json.dumps(schema_definition),
                    "content_hash": digest,
                },
            ).scalar_one()

            indicator_ids: dict[str, UUID] = {}
            for observation in result.observations:
                if observation.indicator_code in indicator_ids:
                    continue
                indicator_ids[observation.indicator_code] = connection.execute(
                    text(
                        """
                        INSERT INTO osint.indicators (code, name, domain)
                        VALUES (:code, :name, 'statistics')
                        ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name
                        RETURNING id
                        """
                    ),
                    {
                        "code": (
                            f"{provider.upper()}:{dataset_external_code}:"
                            f"{observation.indicator_code}"
                        ),
                        "name": observation.indicator_name,
                    },
                ).scalar_one()

            place_ids: dict[str, UUID] = {}
            for observation in result.observations:
                country_code = (observation.country_code or "").upper()
                if not re.fullmatch(r"[A-Z]{2}", country_code) or country_code in place_ids:
                    continue
                place_ids[country_code] = connection.execute(
                    text(
                        """
                        INSERT INTO osint.places (place_type, canonical_name, country_code)
                        VALUES ('country', :canonical_name, :country_code)
                        ON CONFLICT (country_code)
                            WHERE place_type = 'country' AND country_code IS NOT NULL
                        DO UPDATE SET
                            canonical_name = EXCLUDED.canonical_name,
                            updated_at = now()
                        RETURNING id
                        """
                    ),
                    {
                        "canonical_name": observation.country_name or country_code,
                        "country_code": country_code,
                    },
                ).scalar_one()

            observation_rows: list[dict[str, object]] = []
            dimension_rows: list[dict[str, object]] = []
            seen_keys: set[str] = set()
            for observation in result.observations:
                external_key = hashlib.sha256(
                    "|".join(
                        f"{dimension.code}={dimension.value}"
                        for dimension in observation.dimensions
                    ).encode("utf-8")
                ).hexdigest()
                if external_key in seen_keys:
                    continue
                seen_keys.add(external_key)
                observation_id = uuid4()
                value_numeric, value_text, value_json = _numeric_storage(observation.value)
                status = (observation.status or "").lower()
                quality_flag = (
                    "provisional" if "p" in status
                    else "estimated" if "e" in status
                    else "confidential" if "c" in status
                    else "low_reliability" if "u" in status
                    else "missing" if "m" in status
                    else "unknown"
                )
                observation_rows.append(
                    {
                        "id": observation_id,
                        "dataset_version_id": dataset_version_id,
                        "indicator_id": indicator_ids[observation.indicator_code],
                        "place_id": place_ids.get((observation.country_code or "").upper()),
                        "period_start": _period_datetime(observation.period_start),
                        "period_end": _period_datetime(
                            observation.period_end, end_of_period=True
                        ),
                        "published_at": None,
                        "value_numeric": value_numeric,
                        "value_text": value_text,
                        "value_json": value_json,
                        "unit": observation.unit,
                        "quality_flag": quality_flag,
                        "external_key": external_key,
                        "metadata": json.dumps(
                            {
                                "provider": provider,
                                "dataflow_id": dataset_external_code,
                                "country_code": observation.country_code,
                                "country_name": observation.country_name,
                                "period_label": observation.period_label,
                                "status": observation.status,
                                "attributes": observation.attributes,
                                "dimensions": [
                                    {
                                        "code": dimension.code,
                                        "value": dimension.value,
                                        "label": dimension.label,
                                    }
                                    for dimension in observation.dimensions
                                ],
                                "source_policy_version_id": str(policy["id"]),
                            }
                        ),
                    }
                )
                for dimension in observation.dimensions:
                    dimension_rows.append(
                        {
                            "observation_id": observation_id,
                            "dimension_code": dimension.code,
                            "dimension_value": dimension.value,
                            "dimension_label": dimension.label,
                        }
                    )

            if observation_rows:
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.observations (
                            id, dataset_version_id, indicator_id, place_id,
                            period_start, period_end, published_at, value_numeric,
                            value_text, value_json, unit, quality_flag, external_key, metadata
                        )
                        VALUES (
                            :id, :dataset_version_id, :indicator_id, :place_id,
                            :period_start, :period_end, :published_at, :value_numeric,
                            :value_text, CAST(:value_json AS jsonb), :unit,
                            :quality_flag, :external_key, CAST(:metadata AS jsonb)
                        )
                        """
                    ),
                    observation_rows,
                )
            if dimension_rows:
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.observation_dimensions (
                            observation_id, dimension_code, dimension_value, dimension_label
                        )
                        VALUES (
                            :observation_id, :dimension_code, :dimension_value, :dimension_label
                        )
                        """
                    ),
                    dimension_rows,
                )

        return StatisticsPersistSummary(
            dataset_id=dataset_id,
            dataset_version_id=dataset_version_id,
            observations_saved=len(observation_rows),
            duplicate_snapshot=False,
        )

    def finish_fetch_run(
        self,
        fetch_run_id: UUID,
        *,
        items_seen: int,
        items_saved: int,
    ) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE osint.fetch_runs
                    SET status = 'succeeded',
                        finished_at = now(),
                        http_status = 200,
                        items_seen = :items_seen,
                        items_saved = :items_saved
                    WHERE id = :fetch_run_id AND status = 'running'
                    """
                ),
                {
                    "fetch_run_id": fetch_run_id,
                    "items_seen": items_seen,
                    "items_saved": items_saved,
                },
            )
