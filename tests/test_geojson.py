import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest

import satory.ingestion.geojson as geojson_module
import satory.ingestion.rss as rss_module
from satory.ingestion.geojson import GeoJSONAdapter
from satory.ingestion.models import SourceFetchError
from satory.ingestion.rss import RSSAdapter


def _feature_collection() -> bytes:
    return json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": "us7000test",
                    "geometry": {"type": "Point", "coordinates": [-122.3, 37.8, 8.2]},
                    "properties": {
                        "url": "https://earthquake.usgs.gov/earthquakes/eventpage/us7000test",
                        "detail": (
                            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/"
                            "detail/us7000test.geojson"
                        ),
                        "title": "M 3.2 - 5 km NW of Example",
                        "place": "5 km NW of Example",
                        "time": 1767000000000,
                        "updated": 1767000060000,
                        "mag": 3.2,
                        "magType": "ml",
                        "type": "earthquake",
                        "status": "reviewed",
                        "tsunami": 0,
                    },
                }
            ],
        }
    ).encode()


def test_geojson_adapter_normalizes_usgs_feature() -> None:
    payload = _feature_collection()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept"] == "application/geo+json, application/json"
        assert "Satory/" in request.headers["user-agent"]
        return httpx.Response(
            200,
            content=payload,
            headers={"Content-Type": "application/geo+json", "ETag": '"usgs-test"'},
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GeoJSONAdapter(client).fetch(
                "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson"
            )

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert result.http_status == 200
    assert len(result.items) == 1
    item = result.items[0]
    assert item.external_id == "us7000test"
    assert item.canonical_url.endswith("/us7000test")
    assert item.metadata["longitude"] == -122.3
    assert item.metadata["latitude"] == 37.8
    assert item.metadata["magnitude"] == 3.2
    assert item.published_at == datetime.fromtimestamp(1767000000, tz=UTC)



def test_geojson_adapter_normalizes_nasa_eonet_event() -> None:
    payload = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": "EONET_12345",
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[[30.0, 50.0], [31.0, 50.0], [31.0, 51.0], [30.0, 50.0]]],
                    },
                    "properties": {
                        "id": "EONET_12345",
                        "title": "Example severe storm",
                        "description": "Synthetic test event",
                        "link": "https://eonet.gsfc.nasa.gov/api/v3/events/EONET_12345",
                        "date": "2026-12-29T12:00:00Z",
                        "closed": None,
                        "categories": [{"id": "severeStorms", "title": "Severe Storms"}],
                        "sources": [{"id": "NOAA", "url": "https://www.noaa.gov/"}],
                    },
                }
            ],
        }
    ).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GeoJSONAdapter(client).fetch(
                "https://eonet.gsfc.nasa.gov/api/v3/events/geojson?status=open"
            )

    result = asyncio.run(run())
    assert len(result.items) == 1
    item = result.items[0]
    assert item.external_id == "EONET_12345"
    assert item.canonical_url.endswith("/EONET_12345")
    assert item.title == "Example severe storm"
    assert item.metadata["geometry"]["type"] == "Polygon"
    assert item.metadata["eonet_categories"][0]["id"] == "severeStorms"
    assert item.metadata["eonet_sources"][0]["id"] == "NOAA"
    assert item.published_at == datetime(2026, 12, 29, 12, tzinfo=UTC)


def test_geojson_adapter_sends_conditional_headers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["if-none-match"] == '"cached"'
        assert request.headers["if-modified-since"] == "Mon, 29 Dec 2026 10:00:00 GMT"
        return httpx.Response(304, headers={"ETag": '"cached"'}, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GeoJSONAdapter(client).fetch(
                "https://example.org/feed.geojson",
                etag='"cached"',
                last_modified="Mon, 29 Dec 2026 10:00:00 GMT",
            )

    result = asyncio.run(run())
    assert result.status == "not_modified"
    assert result.http_status == 304
    assert result.items == ()


def test_geojson_adapter_rejects_non_feature_collection() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"events": []}, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await GeoJSONAdapter(client).fetch("https://example.org/events.json")

    with pytest.raises(SourceFetchError, match="FeatureCollection"):
        asyncio.run(run())


def test_geojson_adapter_rejects_excessive_feature_count() -> None:
    payload = json.dumps(
        {"type": "FeatureCollection", "features": [{}, {}, {}]}
    ).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await GeoJSONAdapter(client, max_features=2).fetch(
                "https://example.org/events.geojson"
            )

    with pytest.raises(SourceFetchError, match="feature-count limit"):
        asyncio.run(run())


def test_geojson_adapter_stops_reading_when_stream_exceeds_byte_limit() -> None:
    class OversizedStream(httpx.AsyncByteStream):
        def __init__(self) -> None:
            self.yielded = 0

        async def __aiter__(self):
            self.yielded += 1
            yield b"123456"
            self.yielded += 1
            raise AssertionError("adapter read beyond the first oversized chunk")

        async def aclose(self) -> None:
            return None

    stream = OversizedStream()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await GeoJSONAdapter(client, max_response_bytes=5).fetch(
                "https://example.org/events.geojson"
            )

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run())
    assert stream.yielded == 1


def test_rss_adapter_stops_reading_when_stream_exceeds_byte_limit() -> None:
    class OversizedStream(httpx.AsyncByteStream):
        def __init__(self) -> None:
            self.yielded = 0

        async def __aiter__(self):
            self.yielded += 1
            yield b"123456"
            self.yielded += 1
            raise AssertionError("adapter read beyond the first oversized chunk")

        async def aclose(self) -> None:
            return None

    stream = OversizedStream()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await RSSAdapter(client, max_response_bytes=5).fetch(
                "https://example.org/feed.xml"
            )

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run())
    assert stream.yielded == 1


@pytest.mark.parametrize(
    ("adapter_factory", "url", "access_method", "feed_format"),
    [
        (GeoJSONAdapter, "https://trusted.example/events.geojson", "rest", "geojson"),
        (RSSAdapter, "https://trusted.example/feed.xml", "rss", "rss"),
    ],
)
def test_source_adapters_reject_redirects_without_following_them(
    adapter_factory, url, access_method, feed_format
) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(
            302,
            headers={"Location": "https://unreviewed.example/collect"},
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = adapter_factory(client)
            return await adapter.fetch(
                url, access_method=access_method, feed_format=feed_format
            )

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run())
    assert requests == [url]


def test_rss_adapter_returns_not_modified_for_http_304() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["if-none-match"] == '"cached"'
        assert request.headers["if-modified-since"] == "Mon, 29 Dec 2026 10:00:00 GMT"
        return httpx.Response(304, headers={"ETag": '"cached"'}, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client).fetch(
                "https://example.org/feed.xml",
                etag='"cached"',
                last_modified="Mon, 29 Dec 2026 10:00:00 GMT",
            )

    result = asyncio.run(run())
    assert result.status == "not_modified"
    assert result.http_status == 304
    assert result.items == ()


@pytest.mark.parametrize("limit", [0, -1])
def test_source_adapters_reject_non_positive_response_limits(limit: int) -> None:
    with pytest.raises(ValueError, match="limit must be positive"):
        RSSAdapter(httpx.AsyncClient(), max_response_bytes=limit)
    with pytest.raises(ValueError, match="limits must be positive"):
        GeoJSONAdapter(httpx.AsyncClient(), max_response_bytes=limit)


@pytest.mark.parametrize(
    ("module", "adapter_factory", "url", "access_method", "feed_format"),
    [
        (rss_module, RSSAdapter, "https://feed.example.org/feed.xml", "rss", "rss"),
        (
            geojson_module,
            GeoJSONAdapter,
            "https://feed.example.org/events.geojson",
            "rest",
            "geojson",
        ),
    ],
)
def test_production_source_adapters_pin_dns_before_connecting(
    monkeypatch, module, adapter_factory, url, access_method, feed_format
) -> None:
    resolved = []
    connected = []

    async def resolver(hostname: str, port: int) -> tuple[str, ...]:
        resolved.append((hostname, port))
        return ("8.8.8.8",)

    def transport_factory(addresses):
        connected.extend(addresses)
        return httpx.MockTransport(
            lambda request: httpx.Response(304, request=request)
        )

    monkeypatch.setattr(module, "_PinnedHTTPTransport", transport_factory)

    async def run():
        async with httpx.AsyncClient() as client:
            adapter = adapter_factory(client, pin_dns=True, resolver=resolver)
            return await adapter.fetch(
                url, access_method=access_method, feed_format=feed_format
            )

    result = asyncio.run(run())
    assert result.status == "not_modified"
    assert resolved == [("feed.example.org", 443)]
    assert connected == ["8.8.8.8"]

@pytest.mark.parametrize(
    ("adapter_factory", "url", "access_method", "feed_format"),
    [
        (RSSAdapter, "https://user:secret@feed.example.org/feed.xml", "rss", "rss"),
        (GeoJSONAdapter, "https://feed.example.org/events.geojson#fragment", "rest", "geojson"),
    ],
)
def test_dns_pinned_source_rejects_credentials_and_fragments(
    adapter_factory, url, access_method, feed_format
) -> None:
    resolved = []

    async def resolver(hostname: str, port: int) -> tuple[str, ...]:
        resolved.append((hostname, port))
        return ("8.8.8.8",)

    async def run():
        async with httpx.AsyncClient() as client:
            adapter = adapter_factory(client, pin_dns=True, resolver=resolver)
            return await adapter.fetch(
                url, access_method=access_method, feed_format=feed_format
            )

    with pytest.raises(SourceFetchError, match="credential-free HTTPS URL"):
        asyncio.run(run())
    assert resolved == []


def test_geojson_adapter_preserves_nws_alert_geometry_and_properties():
    payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "https://api.weather.gov/alerts/CI.TEST.1",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [-101.0, 39.0],
                        [-99.0, 39.0],
                        [-99.0, 41.0],
                        [-101.0, 41.0],
                        [-101.0, 39.0],
                    ]],
                },
                "properties": {
                    "id": "https://api.weather.gov/alerts/CI.TEST.1",
                    "event": "Tornado Warning",
                    "headline": "Synthetic warning",
                    "description": "Test alert description",
                    "instruction": "Take shelter immediately.",
                    "areaDesc": "Test County, KS",
                    "severity": "Severe",
                    "urgency": "Immediate",
                    "certainty": "Observed",
                    "status": "Actual",
                    "messageType": "Alert",
                    "sent": "2026-12-29T10:00:00-06:00",
                    "effective": "2026-12-29T10:00:00-06:00",
                    "onset": "2026-12-29T10:05:00-06:00",
                    "expires": "2026-12-29T10:30:00-06:00",
                },
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept"] == "application/geo+json, application/json"
        return httpx.Response(200, json=payload, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GeoJSONAdapter(client).fetch(
                "https://api.weather.gov/alerts/active",
                access_method="rest",
                feed_format="geojson",
            )

    result = asyncio.run(run())
    assert len(result.items) == 1
    item = result.items[0]
    assert item.canonical_url == "https://api.weather.gov/alerts/CI.TEST.1"
    assert item.title == "Synthetic warning"
    assert "Test alert description" in item.summary
    assert "Take shelter immediately." in item.summary
    assert item.metadata["alert_instruction"] == "Take shelter immediately."
    assert item.metadata["event_type"] == "Tornado Warning"
    assert item.metadata["geometry"]["type"] == "Polygon"
    assert item.metadata["alert_severity"] == "Severe"
    assert item.metadata["alert_urgency"] == "Immediate"
    assert item.metadata["alert_area_description"] == "Test County, KS"
    assert item.metadata["alert_onset"] == "2026-12-29T10:05:00-06:00"
    assert item.metadata["alert_expires"] == "2026-12-29T10:30:00-06:00"
