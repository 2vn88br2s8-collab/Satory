import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.firms import FirmsCSVAdapter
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
        pin_dns: bool = False,
        resolver=resolve_public_host,
    ) -> None:
        if max_response_bytes < 1 or max_features < 1:
            raise ValueError("GeoJSON response and feature limits must be positive")
        self._client = client
        self._user_agent = user_agent
        self._max_response_bytes = max_response_bytes
        self._max_features = max_features
        self._pin_dns = pin_dns
        self._resolver = resolver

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
        request_client = self._client
        try:
            if self._pin_dns:
                parsed = urlsplit(url)
                if (
                    parsed.scheme != "https"
                    or not parsed.hostname
                    or parsed.username is not None
                    or parsed.password is not None
                    or parsed.fragment
                ):
                    raise SourceFetchError(
                        "Source endpoint must be a credential-free HTTPS URL without a fragment",
                        retryable=False,
                    )
                try:
                    port = parsed.port or 443
                    addresses = await self._resolver(parsed.hostname, port)
                except ValueError as exc:
                    raise SourceFetchError(str(exc), retryable=False) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=self._client.timeout,
                    headers=self._client.headers,
                )
            async with request_client.stream(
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
        finally:
            if request_client is not self._client:
                await request_client.aclose()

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
            if not isinstance(geometry, dict):
                geometry = {}
            feature_id = _as_text(feature.get("id"))
            property_id = _as_text(properties.get("id"))
            external_id = _as_text(
                feature_id
                or property_id
                or properties.get("code")
                or properties.get("url")
            )
            canonical_url = _as_text(
                properties.get("url")
                or properties.get("link")
                or properties.get("detail")
                or (
                    property_id
                    if property_id and property_id.startswith(("https://", "http://"))
                    else None
                )
                or (
                    feature_id
                    if feature_id and feature_id.startswith(("https://", "http://"))
                    else None
                )
            )
            if not external_id or not canonical_url:
                continue

            coordinates = geometry.get("coordinates")
            longitude = (
                coordinates[0]
                if geometry.get("type") == "Point"
                and isinstance(coordinates, list)
                and len(coordinates) > 0
                else None
            )
            latitude = (
                coordinates[1]
                if geometry.get("type") == "Point"
                and isinstance(coordinates, list)
                and len(coordinates) > 1
                else None
            )
            depth_km = (
                coordinates[2]
                if geometry.get("type") == "Point"
                and isinstance(coordinates, list)
                and len(coordinates) > 2
                else None
            )
            metadata = {
                "provider": "GeoJSON",
                "geojson_type": feature.get("type"),
                "geometry": geometry,
                "longitude": longitude,
                "latitude": latitude,
                "depth_km": depth_km,
                "eonet_categories": properties.get("categories"),
                "eonet_sources": properties.get("sources"),
                "eonet_closed": properties.get("closed"),
                "eonet_magnitude_value": properties.get("magnitudeValue"),
                "eonet_magnitude_unit": properties.get("magnitudeUnit"),
                "magnitude": properties.get("mag"),
                "magnitude_type": properties.get("magType"),
                "place": properties.get("place"),
                "event_type": properties.get("event") or properties.get("type"),
                "event_status": properties.get("status"),
                "tsunami": properties.get("tsunami"),
                "felt": properties.get("felt"),
                "alert": properties.get("alert"),
                "significance": properties.get("sig"),
                "network": properties.get("net"),
                "detail_url": properties.get("detail"),
                "provider_updated_at": properties.get("updated"),
                "alert_severity": properties.get("severity"),
                "alert_urgency": properties.get("urgency"),
                "alert_certainty": properties.get("certainty"),
                "alert_status": properties.get("status"),
                "alert_message_type": properties.get("messageType"),
                "alert_effective": properties.get("effective"),
                "alert_onset": properties.get("onset"),
                "alert_expires": properties.get("expires"),
                "alert_ends": properties.get("ends"),
                "alert_response": properties.get("response"),
                "alert_area_description": properties.get("areaDesc"),
                "alert_description": properties.get("description"),
                "alert_instruction": properties.get("instruction"),
                "alert_sender_name": properties.get("senderName"),
                "alert_headline": properties.get("headline"),
                "alert_category": properties.get("category"),
                "alert_references": properties.get("references"),
            }
            summary_text = _as_text(
                properties.get("summary")
                or properties.get("description")
                or properties.get("headline")
                or properties.get("place")
                or properties.get("abstract")
            )
            instruction_text = _as_text(properties.get("instruction"))
            if instruction_text:
                summary_text = (
                    f"{summary_text or ''}\n\nInstructions: {instruction_text}"
                ).strip()

            items.append(
                FeedItem(
                    external_id=external_id,
                    canonical_url=canonical_url,
                    title=_as_text(
                        properties.get("title")
                        or properties.get("headline")
                        or properties.get("event")
                        or properties.get("place")
                    ),
                    summary=summary_text,
                    published_at=_as_datetime(
                        properties.get("time")
                        or properties.get("updated")
                        or properties.get("sent")
                        or properties.get("effective")
                        or properties.get("onset")
                        or properties.get("date")
                    ),
                    language=_as_text(properties.get("language")) or "en",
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

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        firms_map_key: str | None = None,
    ) -> None:
        self._firms = FirmsCSVAdapter(
            client, map_key=firms_map_key, pin_dns=pin_dns, resolver=resolver
        )
        self._rss = RSSAdapter(client, pin_dns=pin_dns, resolver=resolver)
        self._geojson = GeoJSONAdapter(client, pin_dns=pin_dns, resolver=resolver)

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
        if access_method == "rest" and feed_format == "firms_csv":
            return await self._firms.fetch(
                url,
                etag=etag,
                last_modified=last_modified,
                access_method=access_method,
                feed_format=feed_format,
                config=config,
            )
        if access_method == "rest" and feed_format == "geojson":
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
