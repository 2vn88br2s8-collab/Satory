"""Authenticated, read-only news feed over ingested articles and geolocated events."""

import re
import unicodedata
from datetime import datetime
from difflib import SequenceMatcher
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text

from satory.auth import AuthenticatedRequest, get_request_context

router = APIRouter(prefix="/api/v1/news", tags=["news"])


def _normalized_headline(value: str | None) -> str:
    if not value:
        return ""
    folded = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"[\w]+", folded, flags=re.UNICODE))


def _probable_headline_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates = []
    for index, left in enumerate(items):
        left_title = _normalized_headline(left.get("title"))
        if len(left_title) < 48 or len(left_title) > 300 or len(left_title.split()) < 6:
            continue
        for right in items[index + 1:]:
            left_publisher = left["source"]["publisher_id"] or left["source"]["id"]
            right_publisher = right["source"]["publisher_id"] or right["source"]["id"]
            if left_publisher == right_publisher:
                continue
            right_title = _normalized_headline(right.get("title"))
            if len(right_title) < 48 or len(right_title) > 300 or len(right_title.split()) < 6:
                continue
            if (
                left.get("content_fingerprint")
                and left.get("content_fingerprint") == right.get("content_fingerprint")
            ):
                continue
            left_time, right_time = left.get("published_at"), right.get("published_at")
            if (
                left_time is not None
                and right_time is not None
                and abs((left_time - right_time).total_seconds()) > 259200
            ):
                continue
            score = SequenceMatcher(None, left_title, right_title).ratio()
            if score >= 0.92:
                candidates.append({
                    "method": "normalized_headline_similarity_v1",
                    "similarity": round(score, 4),
                    "document_version_ids": [
                        left["document_version_id"],
                        right["document_version_id"],
                    ],
                    "publisher_names": [
                        left["source"]["publisher_name"],
                        right["source"]["publisher_name"],
                    ],
                    "origin_status": "unknown",
                    "interpretation": (
                        "Похожий заголовок требует ручной проверки и не доказывает "
                        "общий первоисточник."
                    ),
                })
    return candidates


@router.get("/events")
def news_events(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    q: Annotated[str | None, Query(max_length=300)] = None,
    event_type: Annotated[str | None, Query(max_length=60)] = None,
    source_id: UUID | None = None,
    source: Annotated[str | None, Query(max_length=120)] = None,
    country_code: Annotated[str | None, Query(min_length=2, max_length=2)] = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    west: Annotated[float | None, Query(ge=-180, le=180)] = None,
    south: Annotated[float | None, Query(ge=-90, le=90)] = None,
    east: Annotated[float | None, Query(ge=-180, le=180)] = None,
    north: Annotated[float | None, Query(ge=-90, le=90)] = None,
    geolocated_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    """List ingested news articles; attach event analysis and coordinates when available."""
    if start_at is not None and end_at is not None and start_at > end_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="start_at must not be after end_at",
        )
    bounds = (west, south, east, north)
    if any(value is not None for value in bounds):
        if any(value is None for value in bounds):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="west, south, east and north must be supplied together",
            )
        if south >= north or west == east:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="invalid geographic bounds",
            )

    rows = request.connection.execute(
        text(
            """
            SELECT
                ev.id AS event_id,
                ev.title AS event_title,
                ev.description AS event_description,
                ev.event_type,
                ev.event_status,
                ev.occurred_from,
                ev.occurred_to,
                dv.id AS document_version_id,
                dv.title AS article_title,
                dv.body_text AS article_summary,
                dv.language,
                dv.published_at,
                dv.captured_at,
                d.canonical_url AS source_url,
                s.id AS source_id,
                s.name AS source_name,
                s.country_code,
                s.reliability_grade,
                ev.metadata AS event_metadata,
                ST_AsGeoJSON(loc.geom)::jsonb AS geometry,
                loc.location_role,
                loc.precision_level,
                loc.accuracy_m
            FROM osint.documents AS d
            JOIN osint.sources AS s ON s.id = d.source_id AND s.status = 'active'
            JOIN osint.document_versions AS dv ON dv.id = d.current_version_id
            LEFT JOIN LATERAL (
                SELECT
                    e.id,
                    e.event_status AS event_status,
                    ev.title,
                    ev.description,
                    ev.event_type,
                    ev.occurred_from,
                    ev.occurred_to,
                    ev.metadata
                FROM osint.event_documents AS ed
                JOIN osint.events AS e ON e.id = ed.event_id
                JOIN osint.event_versions AS ev
                  ON ev.event_id = e.id AND ev.recorded_to IS NULL
                WHERE ed.document_version_id = dv.id
                ORDER BY ed.relevance DESC NULLS LAST, e.id
                LIMIT 1
            ) AS ev ON true
            LEFT JOIN LATERAL (
                SELECT el.geom, el.location_role, el.precision_level, el.accuracy_m
                FROM osint.event_locations AS el
                WHERE el.event_id = ev.id AND el.geom IS NOT NULL
                ORDER BY el.id DESC
                LIMIT 1
            ) AS loc ON true
            WHERE d.status = 'active'
              AND d.document_type = 'article'
              AND (
                  CAST(:q AS text) IS NULL
                  OR concat_ws(' ', ev.title, ev.description, dv.title, dv.body_text)
                      ILIKE '%' || CAST(:q AS text) || '%'
              )
              AND (
                  CAST(:event_type AS text) IS NULL
                  OR ev.event_type = :event_type
              )
              AND (CAST(:source_id AS uuid) IS NULL OR s.id = :source_id)
              AND (
                  CAST(:source AS text) IS NULL
                  OR s.name ILIKE '%' || CAST(:source AS text) || '%'
              )
              AND (CAST(:country_code AS text) IS NULL OR s.country_code = :country_code)
              AND (
                  CAST(:start_at AS timestamptz) IS NULL
                  OR COALESCE(ev.occurred_to, ev.occurred_from, dv.published_at, dv.captured_at)
                      >= CAST(:start_at AS timestamptz)
              )
              AND (
                  CAST(:end_at AS timestamptz) IS NULL
                  OR COALESCE(ev.occurred_from, dv.published_at, dv.captured_at)
                      <= CAST(:end_at AS timestamptz)
              )
              AND (NOT :geolocated_only OR loc.geom IS NOT NULL)
              AND (
                  CAST(:west AS double precision) IS NULL
                  OR ST_Intersects(
                      loc.geom,
                      CASE
                        WHEN :west <= :east
                        THEN ST_MakeEnvelope(:west, :south, :east, :north, 4326)
                        ELSE ST_Union(
                          ST_MakeEnvelope(:west, :south, 180, :north, 4326),
                          ST_MakeEnvelope(-180, :south, :east, :north, 4326)
                        )
                      END
                  )
              )
            ORDER BY COALESCE(dv.published_at, ev.occurred_from, dv.captured_at) DESC,
                     dv.captured_at DESC
            LIMIT :limit
            """
        ),
        {
            "q": q.strip() if q and q.strip() else None,
            "event_type": event_type,
            "source_id": source_id,
            "source": source.strip() if source and source.strip() else None,
            "country_code": country_code.upper() if country_code else None,
            "start_at": start_at,
            "end_at": end_at,
            "west": west,
            "south": south,
            "east": east,
            "north": north,
            "geolocated_only": geolocated_only,
            "limit": limit,
        },
    ).mappings().all()

    items = []
    for row in rows:
        geometry = row["geometry"]
        items.append(
            {
                "event_id": str(row["event_id"]) if row["event_id"] else None,
                "document_version_id": str(row["document_version_id"]),
                "title": row["event_title"] or row["article_title"] or "Без заголовка",
                "description": row["event_description"] or row["article_summary"],
                "event_type": row["event_type"] or "unclassified",
                "event_status": row["event_status"],
                "occurred_from": row["occurred_from"],
                "occurred_to": row["occurred_to"],
                "published_at": row["published_at"],
                "collected_at": row["captured_at"],
                "language": row["language"],
                "source": {
                    "id": str(row["source_id"]),
                    "name": row["source_name"],
                    "url": row["source_url"],
                    "country_code": row["country_code"],
                    "reliability_grade": row["reliability_grade"],
                },
                "location": {
                    "geometry": geometry,
                    "role": row["location_role"],
                    "precision": row["precision_level"],
                    "accuracy_m": row["accuracy_m"],
                }
                if geometry
                else None,
                "metadata": row["event_metadata"] or {},
            }
        )
    return {"count": len(items), "items": items}


@router.get("/events/{event_id}/coverage")
def event_source_coverage(
    event_id: UUID,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    """Summarize linked publications and source diversity without scoring truth."""
    rows = request.connection.execute(
        text(
            """
            WITH linked_documents AS (
                SELECT
                    ed.document_version_id,
                    array_agg(DISTINCT ed.relation_type)
                        FILTER (WHERE ed.relation_type IS NOT NULL) AS relation_types,
                    max(ed.relevance) AS relevance
                FROM osint.event_documents AS ed
                JOIN osint.document_versions AS linked_dv
                  ON linked_dv.id = ed.document_version_id
                JOIN osint.documents AS linked_d
                  ON linked_d.id = linked_dv.document_id
                 AND linked_d.current_version_id = linked_dv.id
                 AND linked_d.status = 'active'
                JOIN osint.sources AS linked_s
                  ON linked_s.id = linked_d.source_id AND linked_s.status = 'active'
                WHERE ed.event_id = :event_id
                GROUP BY ed.document_version_id
            ),
            paged_documents AS (
                SELECT *
                FROM linked_documents
                ORDER BY relevance DESC NULLS LAST, document_version_id ASC
                LIMIT :fetch_limit OFFSET :offset
            )
            SELECT
                e.id AS event_id,
                current_event.title AS event_title,
                dv.id AS document_version_id,
                dv.title AS article_title,
                dv.published_at,
                dv.captured_at,
                d.canonical_url AS source_url,
                s.id AS source_id,
                s.name AS source_name,
                s.publisher_id,
                COALESCE(sp.name, s.name) AS publisher_name,
                s.country_code,
                s.reliability_grade,
                linked_documents.relation_types,
                linked_documents.relevance,
                latest_fetch.content_sha256
            FROM osint.events AS e
            LEFT JOIN LATERAL (
                SELECT ev.title
                FROM osint.event_versions AS ev
                WHERE ev.event_id = e.id AND ev.recorded_to IS NULL
                ORDER BY ev.recorded_from DESC
                LIMIT 1
            ) AS current_event ON true
            LEFT JOIN paged_documents AS linked_documents
              ON TRUE
            LEFT JOIN osint.document_versions AS dv
              ON dv.id = linked_documents.document_version_id
            LEFT JOIN osint.documents AS d
              ON d.id = dv.document_id
             AND d.current_version_id = dv.id
             AND d.status = 'active'
            LEFT JOIN osint.sources AS s
              ON s.id = d.source_id AND s.status = 'active'
            LEFT JOIN osint.source_publishers AS sp ON sp.id = s.publisher_id
            LEFT JOIN LATERAL (
                SELECT osint.article_content_fingerprint(dv.id) AS content_sha256
            ) AS latest_fetch ON true
            WHERE e.id = :event_id

            """
        ),
        {"event_id": event_id, "fetch_limit": limit + 1, "offset": offset},
    ).mappings().all()

    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    items_truncated = len(rows) > limit
    rows = rows[:limit]

    items_by_document: dict[UUID, dict[str, Any]] = {}
    for row in rows:
        document_version_id = row["document_version_id"]
        if document_version_id is None or row["source_id"] is None:
            continue
        item = items_by_document.get(document_version_id)
        if item is None:
            item = {
                "document_version_id": str(document_version_id),
                "title": row["article_title"],
                "published_at": row["published_at"],
                "collected_at": row["captured_at"],
                "url": row["source_url"],
                "source": {
                    "id": str(row["source_id"]),
                    "name": row["source_name"],
                    "publisher_id": str(row["publisher_id"]) if row["publisher_id"] else None,
                    "publisher_name": row["publisher_name"],
                    "country_code": row["country_code"],
                    "reliability_grade": row["reliability_grade"],
                },
                "relation_types": [],
                "link_relevance": (
                    float(row["relevance"]) if row["relevance"] is not None else None
                ),
                "content_fingerprint": (
                    bytes(row["content_sha256"]).hex()
                    if row.get("content_sha256") is not None
                    else None
                ),
            }
            items_by_document[document_version_id] = item
        relation_types = row.get("relation_types") or []
        legacy_relation_type = row.get("relation_type")
        if legacy_relation_type and legacy_relation_type not in relation_types:
            relation_types = [*relation_types, legacy_relation_type]
        for relation_type in relation_types:
            if relation_type and relation_type not in item["relation_types"]:
                item["relation_types"].append(relation_type)
        if row["relevance"] is not None and (
            item["link_relevance"] is None or float(row["relevance"]) > item["link_relevance"]
        ):
            item["link_relevance"] = float(row["relevance"])
    items = list(items_by_document.values())
    exact_groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        fingerprint = item["content_fingerprint"]
        if fingerprint:
            exact_groups.setdefault(fingerprint, []).append(item)

    duplicate_groups = []
    for fingerprint, group_items in exact_groups.items():
        if len(group_items) < 2:
            continue
        source_count = len({item["source"]["id"] for item in group_items})
        publisher_count = len({
            item["source"]["publisher_id"] or item["source"]["id"]
            for item in group_items
        })
        group_id = f"sha256:{fingerprint[:16]}"
        for item in group_items:
            item["duplicate_group_id"] = group_id
            item["duplicate_publication_count"] = len(group_items)
            item["duplicate_source_count"] = source_count
            item["duplicate_publisher_count"] = publisher_count
            item["duplicate_method"] = "exact_extracted_content_sha256"
            item["origin_status"] = "unknown"
        duplicate_groups.append({
            "group_id": group_id,
            "method": "exact_extracted_content_sha256",
            "publication_count": len(group_items),
            "source_count": source_count,
            "publisher_count": publisher_count,
            "origin_status": "unknown",
            "document_version_ids": [
                item["document_version_id"] for item in group_items
            ],
        })

    lineage_rows = request.connection.execute(
        text(
            """
            SELECT
                child_dv.id AS child_document_version_id,
                child_dv.title AS child_title,
                child_d.canonical_url AS child_url,
                child_s.name AS child_source_name,
                parent_dv.id AS parent_document_version_id,
                parent_dv.title AS parent_title,
                parent_d.canonical_url AS parent_url,
                parent_s.name AS parent_source_name,
                sl.lineage_type,
                sl.confidence,
                sl.method,
                sl.created_at
            FROM osint.source_lineage AS sl
            JOIN osint.document_versions AS child_dv
              ON child_dv.raw_object_id = sl.child_raw_object_id
            JOIN osint.documents AS child_d
              ON child_d.id = child_dv.document_id AND child_d.status = 'active'
            JOIN osint.sources AS child_s
              ON child_s.id = child_d.source_id AND child_s.status = 'active'
            LEFT JOIN LATERAL (
                SELECT
                    candidate_dv.id,
                    candidate_dv.title,
                    candidate_dv.document_id
                FROM osint.document_versions AS candidate_dv
                JOIN osint.documents AS candidate_d
                  ON candidate_d.id = candidate_dv.document_id
                 AND candidate_d.status = 'active'
                WHERE candidate_dv.raw_object_id = sl.parent_raw_object_id
                ORDER BY candidate_dv.captured_at DESC, candidate_dv.id
                LIMIT 1
            ) AS parent_dv ON TRUE
            LEFT JOIN osint.documents AS parent_d
              ON parent_d.id = parent_dv.document_id AND parent_d.status = 'active'
            LEFT JOIN osint.sources AS parent_s
              ON parent_s.id = parent_d.source_id AND parent_s.status = 'active'
            WHERE child_dv.id = ANY(:document_version_ids)
            ORDER BY sl.created_at DESC, sl.id
            LIMIT 201
            """
        ),
        {"document_version_ids": list(items_by_document)},
    ).mappings().all()
    provenance_edges_truncated = len(lineage_rows) > 200
    lineage_rows = lineage_rows[:200]
    provenance_edges = [
        {
            "child_document_version_id": str(row["child_document_version_id"]),
            "child_title": row["child_title"],
            "child_url": row["child_url"],
            "child_source": row["child_source_name"],
            "parent_document_version_id": (
                str(row["parent_document_version_id"])
                if row["parent_document_version_id"]
                else None
            ),
            "parent_title": row["parent_title"],
            "parent_url": row["parent_url"],
            "parent_source": row["parent_source_name"],
            "relation_type": row["lineage_type"],
            "confidence": (
                float(row["confidence"]) if row["confidence"] is not None else None
            ),
            "method": row["method"],
            "recorded_at": row["created_at"],
            "origin_status": "unknown",
        }
        for row in lineage_rows
    ]

    source_keys = {item["source"]["id"] for item in items}
    publisher_keys = {
        item["source"]["publisher_id"] or item["source"]["id"] for item in items
    }
    return {
        "event_id": str(event_id),
        "event_title": rows[0]["event_title"],
        "publication_count": len(items),
        "item_limit": limit,
        "items_truncated": items_truncated,
        "coverage_truncated": offset > 0 or items_truncated,
        "analysis_scope": (
            "complete_event" if offset == 0 and not items_truncated else "returned_subset"
        ),
        "analysis_is_complete": offset == 0 and not items_truncated,
        "page_offset": offset,
        "previous_offset": max(0, offset - limit) if offset > 0 else None,
        "next_offset": offset + limit if items_truncated else None,
        "source_count": len(source_keys),
        "publisher_count": len(publisher_keys),
        "exact_duplicate_group_count": len(duplicate_groups),
        "duplicate_groups": duplicate_groups,
        "probable_headline_candidates": _probable_headline_candidates(items),
        "provenance_edges": provenance_edges,
        "provenance_edge_limit": 200,
        "provenance_edges_truncated": provenance_edges_truncated,
        "items": items,
        "interpretation": (
            "Количество публикаций и издателей показывает охват источниками, "
            "но не подтверждает истинность события. Перепечатки могут зависеть "
            "от одного первоисточника."
        ),
    }
