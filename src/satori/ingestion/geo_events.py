import json
import math
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Engine, text


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _valid_position(value: object) -> bool:
    if not isinstance(value, list) or len(value) < 2:
        return False
    try:
        longitude, latitude = float(value[0]), float(value[1])
    except (TypeError, ValueError, OverflowError):
        return False
    return (
        math.isfinite(longitude)
        and math.isfinite(latitude)
        and -180 <= longitude <= 180
        and -90 <= latitude <= 90
    )


def _valid_ring(value: object) -> bool:
    return (
        isinstance(value, list)
        and len(value) >= 4
        and all(_valid_position(position) for position in value)
        and value[0][:2] == value[-1][:2]
    )


def _valid_geometry(geometry: object) -> bool:
    if not isinstance(geometry, dict):
        return False
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Point":
        return _valid_position(coordinates)
    if geometry_type == "Polygon":
        return (
            isinstance(coordinates, list)
            and bool(coordinates)
            and all(_valid_ring(ring) for ring in coordinates)
        )
    if geometry_type == "MultiPolygon":
        return (
            isinstance(coordinates, list)
            and bool(coordinates)
            and all(
                isinstance(polygon, list)
                and bool(polygon)
                and all(_valid_ring(ring) for ring in polygon)
                for polygon in coordinates
            )
        )
    return False


class GeoEventMaterializer:
    """Materialize point and alert-area GeoJSON into canonical event locations."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def process_version(self, document_version_id: UUID) -> bool:
        with self._engine.begin() as connection:
            source_document = connection.execute(
                text(
                    """
                    SELECT
                        dv.id,
                        dv.document_id,
                        dv.title,
                        dv.body_text,
                        dv.published_at,
                        dv.captured_at,
                        dv.metadata,
                        d.status AS document_status
                    FROM osint.document_versions AS dv
                    JOIN osint.documents AS d ON d.id = dv.document_id
                    WHERE dv.id = :document_version_id
                    """
                ),
                {"document_version_id": document_version_id},
            ).mappings().first()
            if source_document is None:
                raise LookupError("GeoJSON source document version was not found")
            if source_document["document_status"] != "active":
                return False

            metadata = source_document["metadata"] or {}
            if not isinstance(metadata, dict):
                return False
            geometry = metadata.get("geometry")
            if metadata.get("provider") != "GeoJSON" or not _valid_geometry(geometry):
                return False
            geometry_json = json.dumps(geometry, separators=(",", ":"), allow_nan=False)

            connection.execute(
                text(
                    """
                    SELECT pg_advisory_xact_lock(
                        hashtextextended(CAST(:document_id AS text), 2)
                    )
                    """
                ),
                {"document_id": source_document["document_id"]},
            )
            already_materialized = connection.execute(
                text(
                    """
                    SELECT 1
                    FROM osint.event_documents
                    WHERE document_version_id = :document_version_id
                    LIMIT 1
                    """
                ),
                {"document_version_id": document_version_id},
            ).first()
            if already_materialized:
                return False

            geometry_is_valid = connection.execute(
                text(
                    """
                    SELECT ST_IsValid(
                        ST_SetSRID(ST_GeomFromGeoJSON(:geometry_json), 4326)
                    )
                    """
                ),
                {"geometry_json": geometry_json},
            ).scalar_one()
            if not geometry_is_valid:
                return False

            event_id = connection.execute(
                text(
                    """
                    SELECT ed.event_id
                    FROM osint.event_documents AS ed
                    JOIN osint.document_versions AS prior_dv
                      ON prior_dv.id = ed.document_version_id
                    WHERE prior_dv.document_id = :document_id
                    ORDER BY prior_dv.captured_at DESC
                    LIMIT 1
                    """
                ),
                {"document_id": source_document["document_id"]},
            ).scalar_one_or_none()

            event_type = str(metadata.get("event_type") or "geospatial_event")[:60]
            title = str(source_document["title"] or "Geospatial event")[:1000]
            occurred_from = (
                _parse_datetime(metadata.get("alert_onset"))
                or _parse_datetime(metadata.get("alert_effective"))
                or source_document["published_at"]
            )
            occurred_to = (
                _parse_datetime(metadata.get("alert_ends"))
                or _parse_datetime(metadata.get("alert_expires"))
                or occurred_from
            )
            location_role = (
                "affected_area"
                if geometry["type"] in {"Polygon", "MultiPolygon"}
                else "event_site"
            )
            description = source_document["body_text"] or metadata.get("place")
            if metadata.get("magnitude") is not None:
                magnitude_type = metadata.get("magnitude_type") or "magnitude"
                description = (
                    f"{description or ''} {magnitude_type}: {metadata['magnitude']}."
                ).strip()
            if metadata.get("depth_km") is not None:
                description = (
                    f"{description or ''} Depth: {metadata['depth_km']} km."
                ).strip()

            if event_id is None:
                event_id = connection.execute(
                    text(
                        """
                        INSERT INTO osint.events (
                            event_type, canonical_title, summary, event_status,
                            first_observed_at
                        )
                        VALUES (
                            :event_type, :title, :summary, 'open', :first_observed_at
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "event_type": event_type,
                        "title": title,
                        "summary": source_document["body_text"] or metadata.get("place"),
                        "first_observed_at": source_document["captured_at"],
                    },
                ).scalar_one()
                next_version = 1
                change_reason = "initial_source_report"
            else:
                current_version = connection.execute(
                    text(
                        """
                        SELECT version_no
                        FROM osint.event_versions
                        WHERE event_id = :event_id
                          AND recorded_to IS NULL
                        FOR UPDATE
                        """
                    ),
                    {"event_id": event_id},
                ).scalar_one_or_none()
                next_version = (
                    int(current_version) + 1
                    if current_version is not None
                    else connection.execute(
                        text(
                            """
                            SELECT COALESCE(MAX(version_no), 0) + 1
                            FROM osint.event_versions
                            WHERE event_id = :event_id
                            """
                        ),
                        {"event_id": event_id},
                    ).scalar_one()
                )
                connection.execute(
                    text(
                        """
                        UPDATE osint.event_versions
                        SET recorded_to = now()
                        WHERE event_id = :event_id
                          AND recorded_to IS NULL
                        """
                    ),
                    {"event_id": event_id},
                )
                connection.execute(
                    text(
                        """
                        UPDATE osint.events
                        SET event_type = :event_type,
                            canonical_title = :title,
                            summary = :summary,
                            updated_at = now()
                        WHERE id = :event_id
                        """
                    ),
                    {
                        "event_id": event_id,
                        "event_type": event_type,
                        "title": title,
                        "summary": source_document["body_text"] or metadata.get("place"),
                    },
                )
                change_reason = "source_document_update"

            connection.execute(
                text(
                    """
                    INSERT INTO osint.event_versions (
                        event_id, version_no, title, description, event_type,
                        occurred_from, occurred_to, date_precision, recorded_from,
                        status, change_reason
                    )
                    VALUES (
                        :event_id, :version_no, :title, :description, :event_type,
                        :occurred_from, :occurred_to, :date_precision, now(),
                        'reported', :change_reason
                    )
                    """
                ),
                {
                    "event_id": event_id,
                    "version_no": next_version,
                    "title": title,
                    "description": description,
                    "event_type": event_type,
                    "occurred_from": occurred_from,
                    "occurred_to": occurred_to,
                    "date_precision": "exact" if occurred_from is not None else "unknown",
                    "change_reason": change_reason,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO osint.event_documents (
                        event_id, document_version_id, relation_type, relevance
                    )
                    VALUES (:event_id, :document_version_id, 'reports', 1.0)
                    ON CONFLICT DO NOTHING
                    """
                ),
                {
                    "event_id": event_id,
                    "document_version_id": document_version_id,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO osint.event_locations (
                        event_id, geom, location_role, precision_level, method,
                        source_document_version_id, valid_from, valid_to
                    )
                    VALUES (
                        :event_id,
                        ST_Force2D(
                            ST_SetSRID(ST_GeomFromGeoJSON(:geometry_json), 4326)
                        ),
                        :location_role, :precision_level, 'source_geojson',
                        :document_version_id, :valid_from, :valid_to
                    )
                    """
                ),
                {
                    "event_id": event_id,
                    "geometry_json": geometry_json,
                    "location_role": location_role,
                    "precision_level": (
                        "source_geometry"
                        if location_role == "affected_area"
                        else "source_coordinate"
                    ),
                    "document_version_id": document_version_id,
                    "valid_from": occurred_from,
                    "valid_to": occurred_to,
                },
            )
        return True
