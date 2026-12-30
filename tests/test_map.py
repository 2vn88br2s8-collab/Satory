from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

import satory.main as main
from satory.map import PostgresMapService
from satory.redis_rate_limit import RedisSlidingWindowRateLimiter


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows
        self.statement = None
        self.params = None

    def execute(self, statement, params):
        self.statement = str(statement)
        self.params = params
        return FakeResult(self.rows)


def test_map_service_returns_geojson_feature_collection():
    event_id = uuid4()
    connection = FakeConnection(
        [
            {
                "event_id": event_id,
                "event_status": "open",
                "summary": "Earthquake near Kyiv",
                "title": "Magnitude 4.2 earthquake",
                "description": "Test event",
                "event_type": "earthquake",
                "occurred_from": None,
                "occurred_to": None,
                "location_role": "event_site",
                "accuracy_m": None,
                "precision_level": "source_coordinate",
                "location_method": "source_geojson",
                "source_document_version_id": uuid4(),
                "source_url": "https://example.org/event/1",
                "source_name": "Test source",
                "alert_severity": None,
                "alert_urgency": None,
                "alert_certainty": None,
                "alert_status": None,
                "alert_message_type": None,
                "alert_effective": None,
                "alert_onset": None,
                "alert_expires": None,
                "alert_ends": None,
                "alert_area_description": None,
                "alert_response": None,
                "geometry": {
                    "type": "Point",
                    "coordinates": [30.5234, 50.4501],
                },
            }
        ]
    )

    result = PostgresMapService().events(
        connection,
        west=20,
        south=40,
        east=40,
        north=60,
        limit=9000,
    )

    assert result["type"] == "FeatureCollection"
    assert len(result["features"]) == 1
    feature = result["features"][0]
    assert feature["id"] == str(event_id)
    assert feature["geometry"]["coordinates"] == [30.5234, 50.4501]
    assert feature["properties"]["event_type"] == "earthquake"
    assert feature["properties"]["alert_severity"] is None
    assert "dv.metadata->>'alert_severity'" in connection.statement
    assert connection.params["limit"] == 5000
    assert "ST_Intersects" in connection.statement


def test_map_endpoint_returns_authenticated_geojson(monkeypatch):
    event_id = str(uuid4())
    feature_collection = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "id": event_id, "geometry": None, "properties": {}}],
    }
    context = SimpleNamespace(connection=object())
    calls = []

    def fake_events(connection, **kwargs):
        calls.append((connection, kwargs))
        return feature_collection

    monkeypatch.setattr(main.map_service, "events", fake_events)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/map/events",
            params={
                "west": 20,
                "south": 40,
                "east": 40,
                "north": 60,
                "event_type": "earthquake",
                "limit": 100,
            },
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 200
    assert response.json() == feature_collection
    assert calls[0][0] is context.connection
    assert calls[0][1]["event_type"] == "earthquake"


def test_map_endpoint_rejects_invalid_latitude_bounds(monkeypatch):
    context = SimpleNamespace(connection=object())
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/map/events",
            params={"west": 20, "south": 60, "east": 40, "north": 40},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 422

def test_map_time_filter_includes_events_overlapping_start_boundary():
    connection = FakeConnection([])
    start_at = datetime(2026, 12, 29, tzinfo=UTC)
    PostgresMapService().events(
        connection,
        west=20,
        south=40,
        east=40,
        north=60,
        start_at=start_at,
    )

    assert connection.params["start_at"] == start_at
    assert "COALESCE(ev.occurred_to, ev.occurred_from)" in connection.statement
    assert ">= CAST(:start_at AS timestamptz)" in connection.statement


def test_osm_map_endpoint_returns_authenticated_cached_layer(monkeypatch):
    context = SimpleNamespace(user_id=uuid4(), connection=object())
    calls = []

    async def fake_fetch(layer, **kwargs):
        calls.append((layer, kwargs))
        return SimpleNamespace(
            elements=({"type": "node", "id": 7, "tags": {"name": "Public Office"}},),
            cache_hit=True,
            truncated=False,
            candidate_count=1,
        )

    monkeypatch.setattr(main.overpass_service, "fetch", fake_fetch)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/map/osm",
            params={
                "layer": "government-institutions",
                "west": 20,
                "south": 40,
                "east": 21,
                "north": 41,
            },
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "OSMElementCollection"
    assert body["source"] == "OpenStreetMap"
    assert body["cache_hit"] is True
    assert body["candidate_count"] == 1
    assert body["elements"][0]["id"] == 7
    assert calls[0][0] == "government-institutions"


def test_osm_map_endpoint_rejects_invalid_bounds(monkeypatch):
    context = SimpleNamespace(connection=object())
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/map/osm",
            params={
                "layer": "government-institutions",
                "west": 21,
                "south": 40,
                "east": 20,
                "north": 41,
            },
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 422


def test_osm_map_endpoint_requires_authentication():
    response = TestClient(main.app).get(
        "/api/v1/map/osm",
        params={
            "layer": "government-institutions",
            "west": 20,
            "south": 40,
            "east": 21,
            "north": 41,
        },
    )
    assert response.status_code == 401


def test_osm_map_endpoint_returns_retry_after_when_user_is_rate_limited(monkeypatch):
    context = SimpleNamespace(user_id=uuid4(), connection=object())

    class Limited:
        def check(self, subject):
            assert subject == str(context.user_id)
            return 17

    async def unexpected_fetch(*args, **kwargs):
        raise AssertionError("rate-limited request must not reach Overpass")

    monkeypatch.setattr(main, "osm_rate_limiter", Limited())
    monkeypatch.setattr(main.overpass_service, "fetch", unexpected_fetch)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/map/osm",
            params={
                "layer": "government-institutions",
                "west": 20,
                "south": 40,
                "east": 21,
                "north": 41,
            },
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 429
    assert response.headers["retry-after"] == "17"
    assert response.json()["detail"] == "OSM map request rate limit exceeded"


def test_osm_map_endpoint_fails_closed_when_shared_limiter_is_unavailable(monkeypatch):
    from redis.exceptions import ConnectionError as RedisConnectionError

    context = SimpleNamespace(user_id=uuid4(), connection=object())

    class Unavailable:
        def check(self, subject):
            raise RedisConnectionError("redis unavailable")

    async def unexpected_fetch(*args, **kwargs):
        raise AssertionError("request must not reach Overpass without shared limiter")

    monkeypatch.setattr(main, "osm_rate_limiter", Unavailable())
    monkeypatch.setattr(main.overpass_service, "fetch", unexpected_fetch)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/map/osm",
            params={
                "layer": "government-institutions",
                "west": 20,
                "south": 40,
                "east": 21,
                "north": 41,
            },
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 503
    assert response.json()["detail"] == "shared rate-limit service unavailable"


def test_readiness_fails_when_shared_rate_limiter_is_unavailable(monkeypatch):
    class UnavailableRedis:
        def ping(self):
            raise RedisConnectionError("redis unavailable")

    limiter = object.__new__(RedisSlidingWindowRateLimiter)
    limiter._client = UnavailableRedis()
    monkeypatch.setattr(main, "osm_rate_limiter", limiter)
    monkeypatch.setattr(main, "check_database", lambda: None)

    response = TestClient(main.app).get("/health/ready")

    assert response.status_code == 503
    assert response.json()["detail"] == "shared rate-limit service unavailable"

def test_osm_map_endpoint_rejects_excessive_viewport_before_upstream(monkeypatch):
    context = SimpleNamespace(user_id=uuid4(), connection=object())

    class Allowed:
        def check(self, subject):
            assert subject == str(context.user_id)
            return None

    async def unexpected_fetch(*args, **kwargs):
        raise AssertionError("excessive viewport must be rejected before upstream access")

    monkeypatch.setattr(main, "osm_rate_limiter", Allowed())
    monkeypatch.setattr(main.overpass_service, "fetch", unexpected_fetch)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/map/osm",
            params={
                "layer": "government-institutions",
                "west": 10,
                "south": 20,
                "east": 30,
                "north": 21,
            },
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 422

