import asyncio
import json

import httpx
import pytest

from satory.ingestion.models import SourceFetchError
from satory.webcams import WindyWebcamsClient, normalize_webcam_payload


CAMERA = {
    "webcamId": 123,
    "status": "active",
    "title": "Central square",
    "lastUpdatedOn": "2026-12-29T10:00:00Z",
    "categories": [{"id": "city", "name": "City"}],
    "location": {
        "latitude": 46.48,
        "longitude": 30.73,
        "city": "Odesa",
        "country": "Ukraine",
        "country_code": "UA",
    },
    "images": {"current": {"icon": "https://images-webcams.windy.com/123/current.jpg?token=short"}},
    "urls": {"detail": "https://www.windy.com/webcams/123"},
    "player": {"live": "https://www.windy.com/webcams/123"},
}


def test_normalize_webcam_preserves_geo_and_windy_attribution_links() -> None:
    result = normalize_webcam_payload([CAMERA])
    assert result == [
        {
            "id": "123",
            "cluster_size": 1,
            "title": "Central square",
            "status": "active",
            "latitude": 46.48,
            "longitude": 30.73,
            "city": "Odesa",
            "region": None,
            "country": "Ukraine",
            "country_code": "UA",
            "categories": ["City"],
            "last_updated_on": "2026-12-29T10:00:00Z",
            "image_url": "https://images-webcams.windy.com/123/current.jpg?token=short",
            "detail_url": "https://www.windy.com/webcams/123",
            "live_player_url": "https://www.windy.com/webcams/123",
        }
    ]


def test_normalize_webcam_drops_untrusted_image_and_detail_urls() -> None:
    camera = {
        **CAMERA,
        "images": {"current": {"icon": "http://evil.example/image.jpg"}},
        "urls": {"detail": "https://evil.example/camera"},
    }
    result = normalize_webcam_payload([camera])
    assert result[0]["image_url"] is None
    assert result[0]["detail_url"] is None


def test_normalize_webcam_rejects_invalid_coordinates() -> None:
    camera = {
        **CAMERA,
        "location": {"latitude": 100, "longitude": 30},
    }
    assert normalize_webcam_payload([camera]) == []


def test_windy_client_uses_header_key_and_viewport_query() -> None:
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["key"] = request.headers.get("x-windy-api-key")
        observed["params"] = dict(request.url.params)
        return httpx.Response(200, json=[CAMERA], request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WindyWebcamsClient(
                "private-key", client=client, pin_dns=False
            ).fetch_map(west=30, south=46, east=31, north=47, zoom=4)

    result = asyncio.run(run())
    assert observed["key"] == "private-key"
    assert "private-key" not in str(observed["url"])
    assert observed["params"] == {
        "northLat": "47",
        "eastLon": "31",
        "southLat": "46",
        "westLon": "30",
        "zoom": "4",
        "include": "categories,images,location,player,urls",
        "lang": "en",
    }
    assert result["count"] == 1
    assert result["attribution"] == "Webcams provided by Windy.com"
    assert result["cache_control"] == "no-store"


def test_windy_client_rejects_invalid_viewport_before_network() -> None:
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=[], request=request)
            )
        ) as client:
            return await WindyWebcamsClient(
                "private-key", client=client, pin_dns=False
            ).fetch_map(west=31, south=46, east=30, north=47, zoom=4)

    with pytest.raises(ValueError, match="bounding box"):
        asyncio.run(run())


def test_windy_client_caps_response_size() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 20, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WindyWebcamsClient(
                "private-key",
                client=client,
                pin_dns=False,
                max_response_bytes=10,
            ).fetch_map(west=30, south=46, east=31, north=47, zoom=4)

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run())


def test_windy_client_sanitizes_provider_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WindyWebcamsClient(
                "private-key", client=client, pin_dns=False
            ).fetch_map(west=30, south=46, east=31, north=47, zoom=4)

    with pytest.raises(SourceFetchError) as exc:
        asyncio.run(run())
    assert exc.value.status_code == 429
    assert exc.value.retryable
    assert "private-key" not in str(exc.value)
