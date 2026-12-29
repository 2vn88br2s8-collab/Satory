"""Windy Webcams API client for viewport-scoped, licensed webcam discovery."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import SourceFetchError

WINDY_WEBCAMS_URL = "https://api.windy.com/webcams/api/v3/map/clusters"
WINDY_WEBCAMS_HOST = "api.windy.com"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024


def _safe_https_url(value: Any, *, allowed_hosts: set[str]) -> str | None:
    if not isinstance(value, str):
        return None
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not any(
            parsed.hostname.lower() == host
            or parsed.hostname.lower().endswith("." + host)
            for host in allowed_hosts
        )
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    return value


def _normalize_camera(raw: dict[str, Any]) -> dict[str, Any] | None:
    location = raw.get("location")
    if not isinstance(location, dict):
        return None
    try:
        latitude = float(location.get("latitude"))
        longitude = float(location.get("longitude"))
    except (TypeError, ValueError):
        return None
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        return None

    images = raw.get("images")
    current = images.get("current") if isinstance(images, dict) else None
    image_url = (
        current.get("icon")
        if isinstance(current, dict)
        else None
    )
    image_url = _safe_https_url(
        image_url,
        allowed_hosts={"windy.com"},
    )

    urls = raw.get("urls")
    detail_url = (
        urls.get("detail")
        if isinstance(urls, dict)
        else None
    )
    detail_url = _safe_https_url(
        detail_url,
        allowed_hosts={"windy.com"},
    )

    player = raw.get("player")
    live_player = player.get("live") if isinstance(player, dict) else None
    live_player_url = _safe_https_url(
        live_player,
        allowed_hosts={"www.windy.com", "windy.com"},
    )

    categories = raw.get("categories")
    category_names = [
        item.get("name")
        for item in categories
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ] if isinstance(categories, list) else []

    webcam_id = raw.get("webcamId")
    if webcam_id is None:
        webcam_id = raw.get("id")
    cluster_size = raw.get("clusterSize")
    if not isinstance(webcam_id, (str, int)) and not isinstance(cluster_size, int):
        return None

    return {
        "id": str(webcam_id) if webcam_id is not None else None,
        "cluster_size": cluster_size if isinstance(cluster_size, int) else 1,
        "title": raw.get("title") if isinstance(raw.get("title"), str) else None,
        "status": raw.get("status") if isinstance(raw.get("status"), str) else None,
        "latitude": latitude,
        "longitude": longitude,
        "city": location.get("city") if isinstance(location.get("city"), str) else None,
        "region": location.get("region") if isinstance(location.get("region"), str) else None,
        "country": location.get("country") if isinstance(location.get("country"), str) else None,
        "country_code": (
            location.get("country_code")
            if isinstance(location.get("country_code"), str)
            else None
        ),
        "categories": category_names,
        "last_updated_on": (
            raw.get("lastUpdatedOn")
            if isinstance(raw.get("lastUpdatedOn"), str)
            else None
        ),
        "image_url": image_url,
        "detail_url": detail_url,
        "live_player_url": live_player_url,
    }


def normalize_webcam_payload(payload: Any) -> list[dict[str, Any]]:
    """Normalize V3 map-cluster results while dropping malformed/unlocated entries."""
    if isinstance(payload, list):
        candidates = payload
    elif isinstance(payload, dict):
        candidates = payload.get("webcams")
        if not isinstance(candidates, list):
            candidates = payload.get("clusters")
        if not isinstance(candidates, list):
            candidates = payload.get("result")
    else:
        candidates = None
    if not isinstance(candidates, list):
        raise SourceFetchError("Windy Webcams response has an unknown structure")
    normalized = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        camera = _normalize_camera(candidate)
        if camera is not None:
            normalized.append(camera)
    return normalized


class WindyWebcamsClient:
    """Fetch public webcam metadata for one Cesium viewport; API key stays server-side."""

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        if not api_key.strip():
            raise ValueError("Windy Webcams API key is required")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        self._api_key = api_key
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes

    async def fetch_map(
        self,
        *,
        west: float,
        south: float,
        east: float,
        north: float,
        zoom: int,
    ) -> dict[str, Any]:
        if not all(math.isfinite(value) for value in (west, south, east, north)):
            raise ValueError("viewport coordinates must be finite")
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ValueError("viewport must be a valid non-crossing WGS84 bounding box")
        if not 0 <= zoom <= 4:
            raise ValueError("zoom must be between 0 and 4")

        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(WINDY_WEBCAMS_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "Windy Webcams host failed public DNS validation",
                        retryable=False,
                    ) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(15.0, connect=5.0),
                )
                owns_request_client = True
            if request_client is None:
                request_client = httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(15.0, connect=5.0),
                )
                owns_request_client = True
            async with request_client.stream(
                "GET",
                WINDY_WEBCAMS_URL,
                params={
                    "northLat": north,
                    "eastLon": east,
                    "southLat": south,
                    "westLon": west,
                    "zoom": zoom,
                    "include": "categories,images,location,player,urls",
                    "lang": "en",
                },
                headers={
                    "Accept": "application/json",
                    "x-windy-api-key": self._api_key,
                    "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                },
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise SourceFetchError(
                        "Windy Webcams redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"Windy Webcams API returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=response.status_code in {408, 425, 429}
                        or response.status_code >= 500,
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "Windy Webcams response exceeds the configured byte limit",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    body.extend(chunk)
                fetched_at = datetime.now(UTC)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("Windy Webcams request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise SourceFetchError("Windy Webcams response is not valid JSON") from exc
        webcams = normalize_webcam_payload(payload)
        return {
            "provider": "Windy.com",
            "attribution": "Webcams provided by Windy.com",
            "fetched_at": fetched_at.isoformat(),
            "count": len(webcams),
            "webcams": webcams,
            "cache_control": "no-store",
        }
