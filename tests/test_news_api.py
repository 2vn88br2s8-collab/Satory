from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from satory.auth import get_request_context
from satory.main import app


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Connection:
    def __init__(self, rows):
        self.rows = rows
        self.statement = None
        self.parameters = None

    def execute(self, statement, parameters):
        self.statement = str(statement)
        self.parameters = parameters
        return _Result(self.rows)


def _client(rows=None):
    connection = _Connection(rows or [])
    app.dependency_overrides[get_request_context] = lambda: SimpleNamespace(
        connection=connection
    )
    return TestClient(app), connection


def test_news_feed_preserves_source_and_geolocation_provenance():
    source_id = uuid4()
    event_id = uuid4()
    geometry = {"type": "Point", "coordinates": [30.7, 46.48]}
    row = {
        "event_id": event_id,
        "event_title": "Port infrastructure incident",
        "event_description": "Reported event summary",
        "event_type": "geospatial_event",
        "event_status": "open",
        "occurred_from": datetime(2026, 12, 30, tzinfo=UTC),
        "occurred_to": None,
        "document_version_id": uuid4(),
        "article_title": "Original report",
        "article_summary": "Source summary",
        "language": "en",
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
        "source_url": "https://example.org/report",
        "source_id": source_id,
        "source_name": "Example public source",
        "country_code": "UA",
        "reliability_grade": "B",
        "event_metadata": {"method": "source_geojson"},
        "geometry": geometry,
        "location_role": "event_site",
        "precision_level": "source_coordinate",
        "accuracy_m": 100,
    }
    client, connection = _client([row])
    try:
        response = client.get("/api/v1/news/events?geolocated_only=true&country_code=UA")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    item = payload["items"][0]
    assert item["event_id"] == str(event_id)
    assert item["source"]["id"] == str(source_id)
    assert item["source"]["url"] == "https://example.org/report"
    assert item["location"]["geometry"] == geometry
    assert item["location"]["precision"] == "source_coordinate"
    assert connection.parameters["geolocated_only"] is True
    assert "osint.event_locations" in connection.statement


def test_news_feed_rejects_partial_bounding_box():
    client, _ = _client()
    try:
        response = client.get("/api/v1/news/events?west=20&south=40")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 422


def test_news_feed_rejects_reversed_time_range():
    client, _ = _client()
    try:
        response = client.get(
            "/api/v1/news/events?start_at=2026-12-30T00:00:00Z&end_at=2026-12-29T00:00:00Z"
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 422


def test_news_feed_applies_source_and_viewport_filters():
    client, connection = _client()
    try:
        response = client.get(
            "/api/v1/news/events?source=Public%20Radio&west=20&south=40&east=35&north=55"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert connection.parameters["source"] == "Public Radio"
    assert connection.parameters["west"] == 20
    assert connection.parameters["north"] == 55
    assert "ST_Intersects" in connection.statement
    assert "s.name ILIKE" in connection.statement
