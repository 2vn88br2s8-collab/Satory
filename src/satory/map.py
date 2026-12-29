from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection


class PostgresMapService:
    """GeoJSON event-layer queries over current canonical event projections."""

    def events(
        self,
        connection: Connection,
        *,
        west: float,
        south: float,
        east: float,
        north: float,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        event_type: str | None = None,
        limit: int = 1000,
    ) -> dict[str, Any]:
        bounded_limit = min(max(limit, 1), 5000)
        rows = connection.execute(
            text(
                """
                WITH filtered_locations AS (
                    SELECT el.*
                    FROM osint.event_locations AS el
                    WHERE el.geom IS NOT NULL
                      AND (
                        (
                            :west <= :east
                            AND ST_Intersects(
                                el.geom,
                                ST_MakeEnvelope(:west, :south, :east, :north, 4326)
                            )
                        )
                        OR (
                            :west > :east
                            AND (
                                ST_Intersects(
                                    el.geom,
                                    ST_MakeEnvelope(:west, :south, 180, :north, 4326)
                                )
                                OR ST_Intersects(
                                    el.geom,
                                    ST_MakeEnvelope(-180, :south, :east, :north, 4326)
                                )
                            )
                        )
                      )
                ),
                latest_locations AS (
                    SELECT DISTINCT ON (el.event_id, el.location_role)
                        el.id,
                        el.event_id,
                        el.geom,
                        el.location_role,
                        el.accuracy_m,
                        el.precision_level,
                        el.method,
                        el.source_document_version_id
                    FROM filtered_locations AS el
                    LEFT JOIN osint.document_versions AS location_dv
                      ON location_dv.id = el.source_document_version_id
                    ORDER BY
                        el.event_id,
                        el.location_role,
                        location_dv.captured_at DESC NULLS LAST,
                        el.id DESC
                )
                SELECT
                    e.id AS event_id,
                    e.event_status,
                    e.summary,
                    ev.title,
                    ev.description,
                    ev.event_type,
                    ev.occurred_from,
                    ev.occurred_to,
                    ll.location_role,
                    ll.accuracy_m,
                    ll.precision_level,
                    ll.method AS location_method,
                    ll.source_document_version_id,
                    d.canonical_url AS source_url,
                    s.name AS source_name,
                    dv.metadata->>'alert_severity' AS alert_severity,
                    dv.metadata->>'alert_urgency' AS alert_urgency,
                    dv.metadata->>'alert_certainty' AS alert_certainty,
                    dv.metadata->>'alert_status' AS alert_status,
                    dv.metadata->>'alert_message_type' AS alert_message_type,
                    dv.metadata->>'alert_effective' AS alert_effective,
                    dv.metadata->>'alert_onset' AS alert_onset,
                    dv.metadata->>'alert_expires' AS alert_expires,
                    dv.metadata->>'alert_ends' AS alert_ends,
                    dv.metadata->>'alert_area_description' AS alert_area_description,
                    dv.metadata->>'alert_response' AS alert_response,
                    ST_AsGeoJSON(ll.geom)::jsonb AS geometry
                FROM latest_locations AS ll
                JOIN osint.events AS e ON e.id = ll.event_id
                JOIN osint.event_versions AS ev
                  ON ev.event_id = e.id
                 AND ev.recorded_to IS NULL
                LEFT JOIN osint.document_versions AS dv
                  ON dv.id = ll.source_document_version_id
                LEFT JOIN osint.documents AS d ON d.id = dv.document_id
                LEFT JOIN osint.sources AS s ON s.id = d.source_id
                WHERE (
                    CAST(:start_at AS timestamptz) IS NULL
                    OR COALESCE(ev.occurred_to, ev.occurred_from)
                        >= CAST(:start_at AS timestamptz)
                )
                  AND (
                    CAST(:end_at AS timestamptz) IS NULL
                    OR ev.occurred_from <= CAST(:end_at AS timestamptz)
                )
                  AND (
                    CAST(:event_type AS text) IS NULL
                    OR ev.event_type = CAST(:event_type AS text)
                )
                ORDER BY ev.occurred_from DESC NULLS LAST, e.id
                LIMIT :limit
                """
            ),
            {
                "west": west,
                "south": south,
                "east": east,
                "north": north,
                "start_at": start_at,
                "end_at": end_at,
                "event_type": event_type,
                "limit": bounded_limit,
            },
        ).mappings().all()
        features = []
        for row in rows:
            features.append(
                {
                    "type": "Feature",
                    "id": str(row["event_id"]),
                    "geometry": row["geometry"],
                    "properties": {
                        "event_id": str(row["event_id"]),
                        "title": row["title"],
                        "description": row["description"],
                        "summary": row["summary"],
                        "event_type": row["event_type"],
                        "event_status": row["event_status"],
                        "occurred_from": row["occurred_from"],
                        "occurred_to": row["occurred_to"],
                        "location_role": row["location_role"],
                        "accuracy_m": row["accuracy_m"],
                        "precision_level": row["precision_level"],
                        "location_method": row["location_method"],
                        "source_document_version_id": (
                            str(row["source_document_version_id"])
                            if row["source_document_version_id"]
                            else None
                        ),
                        "source_url": row["source_url"],
                        "source_name": row["source_name"],
                        "alert_severity": row["alert_severity"],
                        "alert_urgency": row["alert_urgency"],
                        "alert_certainty": row["alert_certainty"],
                        "alert_status": row["alert_status"],
                        "alert_message_type": row["alert_message_type"],
                        "alert_effective": row["alert_effective"],
                        "alert_onset": row["alert_onset"],
                        "alert_expires": row["alert_expires"],
                        "alert_ends": row["alert_ends"],
                        "alert_area_description": row["alert_area_description"],
                        "alert_response": row["alert_response"],
                    },
                }
            )
        return {"type": "FeatureCollection", "features": features}
