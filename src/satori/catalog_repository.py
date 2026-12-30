"""Policy-gated persistence for discovered CKAN catalog records."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine

from satori.ckan import CKANCatalogResult
from satori.ingestion.repository import SourceEndpoint


@dataclass(frozen=True, slots=True)
class CatalogPersistSummary:
    packages_seen: int
    datasets_saved: int
    duplicate_versions: int
    raw_pages_saved: int


def _parse_modified(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


class PostgresCatalogRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def persist_ckan_result(
        self,
        endpoint: SourceEndpoint,
        fetch_run_id: UUID,
        result: CKANCatalogResult,
        *,
        page_storage_uris: list[str],
    ) -> CatalogPersistSummary:
        if endpoint.policy_version_id is None:
            raise PermissionError("Catalog source has no reviewed policy version")
        if len(page_storage_uris) != len(result.pages):
            raise ValueError("Each CKAN response page must have an object storage URI")

        datasets_saved = 0
        duplicate_versions = 0
        raw_pages_saved = 0
        with self._engine.begin() as connection:
            policy = connection.execute(
                text(
                    """
                    SELECT spv.id, spv.redistribution_policy
                    FROM osint.source_policy_versions AS spv
                    JOIN osint.sources AS source ON source.id = spv.source_id
                    WHERE spv.id = :policy_version_id
                      AND spv.source_id = :source_id
                      AND source.status IN ('active', 'candidate')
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
                raise PermissionError(
                    "CKAN catalog source policy is no longer current and approved"
                )

            raw_object_ids: dict[int, UUID] = {}
            for index, page in enumerate(result.pages):
                digest = hashlib.sha256(page.raw_payload).digest()
                raw_object_ids[index] = connection.execute(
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
                            :fetched_at, NULL, 'en', :retention_until,
                            CAST(:metadata AS jsonb)
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "source_id": endpoint.source_id,
                        "fetch_run_id": fetch_run_id,
                        "external_id": f"CKAN:page:{page.start}",
                        "canonical_url": endpoint.url,
                        "storage_uri": page_storage_uris[index],
                        "byte_size": len(page.raw_payload),
                        "sha256": digest,
                        "fetched_at": result.fetched_at,
                        "retention_until": result.fetched_at
                        + timedelta(days=endpoint.max_retention_days),
                        "metadata": json.dumps(
                            {
                                "provider": "CKAN",
                                "query": result.query,
                                "page_start": page.start,
                                "total_count": result.total_count,
                                "has_more": result.has_more,
                            }
                        ),
                    },
                ).scalar_one()
                raw_pages_saved += 1

            for page_index, page in enumerate(result.pages):
                for package in page.packages:
                    package_id = str(package["id"])
                    package_name = str(package["name"])
                    title = str(package.get("title") or package_name)
                    description = package.get("notes")
                    organization = package.get("organization")
                    publisher = (
                        organization.get("title") or organization.get("name")
                        if isinstance(organization, dict)
                        else None
                    )
                    package_payload = json.dumps(
                        package,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    ).encode("utf-8")
                    content_hash = hashlib.sha256(package_payload).digest()
                    modified_at = _parse_modified(package.get("metadata_modified"))
                    version_label = (
                        str(package.get("metadata_modified"))
                        if package.get("metadata_modified")
                        else result.fetched_at.isoformat()
                    )
                    dataset_id = connection.execute(
                        text(
                            """
                            INSERT INTO osint.datasets (
                                source_id, external_code, name, description, publisher,
                                dataset_type, license_id
                            )
                            VALUES (
                                :source_id, :external_code, :name, :description,
                                :publisher, 'catalog_record', NULL
                            )
                            ON CONFLICT (source_id, external_code)
                                WHERE external_code IS NOT NULL
                            DO UPDATE SET
                                name = EXCLUDED.name,
                                description = EXCLUDED.description,
                                publisher = EXCLUDED.publisher
                            RETURNING id
                            """
                        ),
                        {
                            "source_id": endpoint.source_id,
                            "external_code": package_id,
                            "name": title,
                            "description": description,
                            "publisher": publisher,
                        },
                    ).scalar_one()

                    existing = connection.execute(
                        text(
                            """
                            SELECT id
                            FROM osint.dataset_versions
                            WHERE dataset_id = :dataset_id
                              AND content_hash = :content_hash
                            """
                        ),
                        {
                            "dataset_id": dataset_id,
                            "content_hash": content_hash,
                        },
                    ).scalar_one_or_none()
                    if existing is not None:
                        duplicate_versions += 1
                        continue

                    schema_definition = {
                        "provider": "CKAN",
                        "package_id": package_id,
                        "package_name": package_name,
                        "title": title,
                        "license_id": package.get("license_id"),
                        "license_title": package.get("license_title"),
                        "license_url": package.get("license_url"),
                        "metadata_created": package.get("metadata_created"),
                        "metadata_modified": package.get("metadata_modified"),
                        "organization": organization,
                        "resources": package.get("resources") or [],
                        "tags": package.get("tags") or [],
                        "groups": package.get("groups") or [],
                        "extras": package.get("extras") or [],
                        "url": package.get("url"),
                        "author": package.get("author"),
                        "maintainer": package.get("maintainer"),
                        "source_policy_version_id": str(policy["id"]),
                        "redistribution_policy": policy["redistribution_policy"],
                    }
                    connection.execute(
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
                            """
                        ),
                        {
                            "dataset_id": dataset_id,
                            "version_label": version_label,
                            "raw_object_id": raw_object_ids[page_index],
                            "published_at": modified_at,
                            "retrieved_at": result.fetched_at,
                            "schema_definition": json.dumps(
                                schema_definition, ensure_ascii=False, default=str
                            ),
                            "content_hash": content_hash,
                        },
                    )
                    datasets_saved += 1

        return CatalogPersistSummary(
            packages_seen=len(result.packages),
            datasets_saved=datasets_saved,
            duplicate_versions=duplicate_versions,
            raw_pages_saved=raw_pages_saved,
        )
