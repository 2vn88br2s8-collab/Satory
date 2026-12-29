import json
from datetime import UTC, datetime
from typing import Any

import httpx

from satory.ingestion.models import FeedItem, FetchResult, SourceFetchError
from satory.ingestion.rss import RSSAdapter


def _as_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value) / 1000, tz=UTC)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    return str(value)


class GeoJSONAdapter:
    """Fetch a GeoJSON FeatureCollection and normalize features into source documents."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        user_agent: str = "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
        max_response_bytes: int = 10 * 1024 * 1024,
        max_features: int = 20_000,
    ) -> None:
        if max_response_bytes < 1 or max_features < 1:
            raise ValueError("GeoJSON response and feature limits must be positive")
        self._client = client
        self._user_agent = user_agent
        self._max_response_bytes = max_response_bytes
        self._max_features = max_features

    async def fetch(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        access_method: str = "rest",
        feed_format: str = "geojson",
        config: dict[str, Any] | None = None,
    ) -> FetchResult:
        if access_method != "rest" or feed_format != "geojson":
            raise SourceFetchError("GeoJSONAdapter received an unsupported endpoint format")

        headers = {
            "Accept": "application/geo+json, application/json",
            "User-Agent": self._user_agent,
        }
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        fetched_at = datetime.now(UTC)
        try:
            async with self._client.stream(
                "GET", url, headers=headers, follow_redirects=False
            ) as response:
                status = response.status_code
                response_headers = response.headers
                if 300 <= status < 400 and status != 304:
                    raise SourceFetchError(
                        "Source redirects are disabled; "
                        "register the destination as a reviewed endpoint",
                        status_code=status,
                        retryable=False,
                    )
                if status == 304:
                    return FetchResult(
                        status="not_modified",
                        http_status=304,
                        fetched_at=fetched_at,
                        items=(),
                        raw_payload=None,
                        etag=response_headers.get("ETag") or etag,
                        last_modified=response_headers.get("Last-Modified") or last_modified,
                        media_type=response_headers.get("Content-Type"),
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"JSON API request failed with HTTP {status}",
                        status_code=status,
                        retryable=status in {408, 425, 429} or status >= 500,
                    ) from exc

                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            f"JSON API response exceeds the {self._max_response_bytes}-byte limit",
                            status_code=status,
                            retryable=False,
                        )
                    body.extend(chunk)
                raw_payload = bytes(body)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError(str(exc), retryable=True) from exc

        try:
            payload = json.loads(raw_payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise SourceFetchError("JSON API response is not valid JSON", retryable=False) from exc

        features = payload.get("features") if isinstance(payload, dict) else None
        if not isinstance(features, list):
            raise SourceFetchError(
                "JSON response is not a GeoJSON FeatureCollection",
                retryable=False,
            )
        if len(features) > self._max_features:
            raise SourceFetchError(
                f"GeoJSON feature-count limit of {self._max_features} exceeded",
                status_code=response.status_code,
                retryable=False,
            )

        items: list[FeedItem] = []
        for feature in features:
            if not isinstance(feature, dict):
                continue
            properties = feature.get("properties") or {}
            if not isinstance(properties, dict):
                continue
            geometry = feature.get("geometry") or {}
            external_id = _as_text(feature.get("id") or properties.get("code"))
            canonical_url = _as_text(properties.get("url") or properties.get("detail"))
            if not external_id or not canonical_url:
                continue

            coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
            longitude = (
                coordinates[0]
                if isinstance(coordinates, list) and len(coordinates) > 0
                else None
            )
            latitude = (
                coordinates[1]
                if isinstance(coordinates, list) and len(coordinates) > 1
                else None
            )
            depth_km = (
                coordinates[2]
                if isinstance(coordinates, list) and len(coordinates) > 2
                else None
            )
            metadata = {
                "provider": "GeoJSON",
                "geojson_type": feature.get("type"),
                "geometry": geometry,
                "longitude": longitude,
                "latitude": latitude,
                "depth_km": depth_km,
                "magnitude": properties.get("mag"),
                "magnitude_type": properties.get("magType"),
                "place": properties.get("place"),
                "event_type": properties.get("type"),
                "event_status": properties.get("status"),
                "tsunami": properties.get("tsunami"),
                "felt": properties.get("felt"),
                "alert": properties.get("alert"),
                "significance": properties.get("sig"),
                "network": properties.get("net"),
                "detail_url": properties.get("detail"),
                "provider_updated_at": properties.get("updated"),
            }
            items.append(
                FeedItem(
                    external_id=external_id,
                    canonical_url=canonical_url,
                    title=_as_text(properties.get("title") or properties.get("place")),
                    summary=_as_text(properties.get("place") or properties.get("description")),
                    published_at=_as_datetime(properties.get("time")),
                    language="en",
                    metadata=metadata,
                )
            )

        return FetchResult(
            status="succeeded",
            http_status=status,
            fetched_at=fetched_at,
            items=tuple(items),
            raw_payload=raw_payload,
            etag=response_headers.get("ETag"),
            last_modified=response_headers.get("Last-Modified"),
            media_type=response_headers.get("Content-Type"),
        )


class MultiSourceAdapter:
    """Dispatch supported source endpoints to RSS/Atom or GeoJSON adapters."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._rss = RSSAdapter(client)
        self._geojson = GeoJSONAdapter(client)

    async def fetch(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        access_method: str,
        feed_format: str,
        config: dict[str, Any] | None = None,
    ) -> FetchResult:
        if access_method in {"rss", "atom"}:
            return await self._rss.fetch(
                url,
                etag=etag,
                last_modified=last_modified,
                access_method=access_method,
                feed_format=feed_format,
                config=config,
            )
        if access_method == "rest":
            return await self._geojson.fetch(
                url,
                etag=etag,
                last_modified=last_modified,
                access_method=access_method,
                feed_format=feed_format,
                config=config,
            )
        raise SourceFetchError(
            f"Unsupported source access method: {access_method}",
            retryable=False,
        )
