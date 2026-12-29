from datetime import UTC, datetime
from unittest.mock import MagicMock
from uuid import uuid4

from satory.ingestion.geo_events import GeoEventMaterializer, _valid_geometry


def test_geo_event_materializer_creates_version_and_point_location():
    document_version_id = uuid4()
    document_id = uuid4()
    event_id = uuid4()
    source_document = {
        "id": document_version_id,
        "document_id": document_id,
        "title": "Magnitude 4.2 earthquake",
        "body_text": "Earthquake near the test region.",
        "published_at": datetime(2026, 12, 29, tzinfo=UTC),
        "captured_at": datetime(2026, 12, 29, 0, 1, tzinfo=UTC),
        "metadata": {
            "provider": "GeoJSON",
            "event_type": "earthquake",
            "geometry": {"type": "Point", "coordinates": [30.5234, 50.4501, 10]},
            "magnitude": 4.2,
            "depth_km": 10,
        },
        "document_status": "active",
    }

    engine = MagicMock()
    connection = MagicMock()
    source_result = MagicMock()
    source_result.mappings.return_value.first.return_value = source_document
    already_result = MagicMock()
    already_result.first.return_value = None
    event_lookup_result = MagicMock()
    event_lookup_result.scalar_one_or_none.return_value = None
    event_insert_result = MagicMock()
    event_insert_result.scalar_one.return_value = event_id
    connection.execute.side_effect = [
        source_result,
        MagicMock(),
        already_result,
        MagicMock(**{"scalar_one.return_value": True}),
        event_lookup_result,
        event_insert_result,
        MagicMock(),
        MagicMock(),
        MagicMock(),
    ]
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    engine.begin.return_value = transaction

    assert GeoEventMaterializer(engine).process_version(document_version_id) is True

    assert connection.execute.call_count == 9
    event_params = connection.execute.call_args_list[5].args[1]
    assert event_params["event_type"] == "earthquake"
    assert event_params["title"] == "Magnitude 4.2 earthquake"
    version_params = connection.execute.call_args_list[6].args[1]
    assert version_params["date_precision"] == "exact"
    location_params = connection.execute.call_args_list[8].args[1]
    assert location_params["geometry_json"] == (
        '{"type":"Point","coordinates":[30.5234,50.4501,10]}'
    )
    assert "ST_GeomFromGeoJSON" in connection.execute.call_args_list[8].args[0].text
    assert "ST_Force2D" in connection.execute.call_args_list[8].args[0].text
    assert location_params["document_version_id"] == document_version_id
    assert location_params["location_role"] == "event_site"


def test_geo_event_materializer_rejects_out_of_range_coordinates():
    document_version_id = uuid4()
    source_document = {
        "id": document_version_id,
        "document_id": uuid4(),
        "title": "Invalid point",
        "body_text": None,
        "published_at": None,
        "captured_at": datetime.now(UTC),
        "metadata": {
            "provider": "GeoJSON",
            "geometry": {"type": "Point", "coordinates": [300, 100]},
        },
        "document_status": "active",
    }
    engine = MagicMock()
    connection = MagicMock()
    result = MagicMock()
    result.mappings.return_value.first.return_value = source_document
    connection.execute.return_value = result
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    engine.begin.return_value = transaction

    assert GeoEventMaterializer(engine).process_version(document_version_id) is False
    assert connection.execute.call_count == 1


def test_geo_event_materializer_is_idempotent_for_document_version():
    document_version_id = uuid4()
    source_document = {
        "id": document_version_id,
        "document_id": uuid4(),
        "title": "Already materialized",
        "body_text": None,
        "published_at": None,
        "captured_at": datetime.now(UTC),
        "metadata": {
            "provider": "GeoJSON",
            "geometry": {"type": "Point", "coordinates": [30, 50]},
        },
        "document_status": "active",
    }
    engine = MagicMock()
    connection = MagicMock()
    source_result = MagicMock()
    source_result.mappings.return_value.first.return_value = source_document
    already_result = MagicMock()
    already_result.first.return_value = (1,)
    connection.execute.side_effect = [source_result, MagicMock(), already_result]
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    engine.begin.return_value = transaction

    assert GeoEventMaterializer(engine).process_version(document_version_id) is False
    assert connection.execute.call_count == 3


def test_geo_event_materializer_accepts_polygon_and_multipolygon_alert_areas():
    polygon = {
        "type": "Polygon",
        "coordinates": [[
            [-100.0, 30.0],
            [-99.0, 30.0],
            [-99.0, 31.0],
            [-100.0, 31.0],
            [-100.0, 30.0],
        ]],
    }
    multipolygon = {
        "type": "MultiPolygon",
        "coordinates": [
            polygon["coordinates"],
            [[
                [-98.0, 30.0],
                [-97.0, 30.0],
                [-97.0, 31.0],
                [-98.0, 31.0],
                [-98.0, 30.0],
            ]],
        ],
    }

    assert _valid_geometry(polygon)
    assert _valid_geometry(multipolygon)
    assert _valid_geometry({
        "type": "Point",
        "coordinates": [30.5234, 50.4501, 10],
    })


def test_geo_event_materializer_rejects_invalid_alert_area_rings():
    assert not _valid_geometry({
        "type": "Polygon",
        "coordinates": [[
            [-100.0, 30.0],
            [-99.0, 30.0],
            [-99.0, 31.0],
            [-100.0, 31.0],
        ]],
    })
    assert not _valid_geometry({
        "type": "MultiPolygon",
        "coordinates": [[[
            [-190.0, 30.0],
            [-99.0, 30.0],
            [-99.0, 31.0],
            [-190.0, 30.0],
        ]]],
    })
    assert not _valid_geometry({"type": "GeometryCollection", "geometries": []})


def test_geo_event_materializer_uses_alert_onset_and_expiry():
    from satory.ingestion.geo_events import _parse_datetime

    assert _parse_datetime("2026-12-29T10:05:00-06:00") == datetime(
        2026, 12, 29, 16, 5, tzinfo=UTC
    )
    assert _parse_datetime("2026-12-29T10:30:00Z") == datetime(
        2026, 12, 29, 10, 30, tzinfo=UTC
    )
    assert _parse_datetime("invalid") is None
