import csv
import hashlib
import io
from datetime import UTC, datetime, time
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import FeedItem, FetchResult, SourceFetchError

_REQUIRED_COLUMNS = {
    "latitude",
    "longitude",
    "acq_date",
    "acq_time",
    "satellite",
    "instrument",
    "confidence",
    "frp",
}


def _number(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _acquired_at(row: dict[str, str]) -> datetime | None:
    date_value = row.get("acq_date", "").strip()
    time_value = row.get("acq_time", "").strip()
    if len(time_value) not in {3, 4} or not time_value.isdigit():
        return None
    try:
        parsed_time = time(int(time_value[:-2]), int(time_value[-2:]))
        return datetime.combine(
            datetime.strptime(date_value, "%Y-%m-%d").date(),
            parsed_time,
            tzinfo=UTC,
        )
    except ValueError:
        return None


def parse_firms_csv(
    payload: bytes,
    *,
    source: str,
    max_rows: int = 20_000,
) -> tuple[FeedItem, ...]:
    """Normalize NASA FIRMS CSV detections without implying they are confirmed fires."""
    if max_rows < 1:
        raise ValueError("FIRMS row limit must be positive")
    try:
        text = payload.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        columns = {name.strip().lower() for name in (reader.fieldnames or [])}
        if not _REQUIRED_COLUMNS.issubset(columns):
            missing = sorted(_REQUIRED_COLUMNS - columns)
            raise SourceFetchError(
                "FIRMS CSV is missing required columns: " + ", ".join(missing),
                retryable=False,
            )
        items: list[FeedItem] = []
        for row_number, raw_row in enumerate(reader):
            if row_number >= max_rows:
                raise SourceFetchError(
                    f"FIRMS row limit of {max_rows} exceeded",
                    retryable=False,
                )
            row: dict[str, str] = {
                str(key).strip().lower(): (value or "").strip()
                for key, value in raw_row.items()
                if key is not None
            }
            latitude = _number(row.get("latitude"))
            longitude = _number(row.get("longitude"))
            acquired_at = _acquired_at(row)
            if (
                latitude is None
                or longitude is None
                or not -90 <= latitude <= 90
                or not -180 <= longitude <= 180
                or acquired_at is None
            ):
                continue

            satellite = row.get("satellite", "unknown")
            instrument = row.get("instrument", "unknown")
            external_id = row.get("id") or hashlib.sha256(
                "|".join(
                    (
                        source,
                        satellite,
                        instrument,
                        acquired_at.isoformat(),
                        f"{latitude:.5f}",
                        f"{longitude:.5f}",
                        row.get("confidence", ""),
                        row.get("frp", ""),
                    )
                ).encode()
            ).hexdigest()
            metadata: dict[str, Any] = {
                "provider": "GeoJSON",
                "data_provider": "NASA FIRMS",
                "source": source,
                "geometry": {"type": "Point", "coordinates": [longitude, latitude]},
                "event_type": "thermal_anomaly",
                "event_status": "detected",
                "latitude": latitude,
                "longitude": longitude,
                "satellite": satellite,
                "instrument": instrument,
                "confidence": row.get("confidence"),
                "brightness": _number(row.get("bright_ti4") or row.get("brightness")),
                "brightness_t31": _number(row.get("bright_ti5") or row.get("bright_t31")),
                "frp_mw": _number(row.get("frp")),
                "scan_km": _number(row.get("scan")),
                "track_km": _number(row.get("track")),
                "daynight": row.get("daynight"),
                "acquisition_date": row.get("acq_date"),
                "acquisition_time_utc": row.get("acq_time"),
                "detection_interpretation": "satellite_thermal_anomaly_not_confirmed_fire",
            }
            items.append(
                FeedItem(
                    external_id=external_id,
                    canonical_url="https://firms.modaps.eosdis.nasa.gov/",
                    title=f"NASA FIRMS thermal anomaly — {satellite}/{instrument}",
                    summary=(
                        f"Satellite thermal anomaly at {latitude:.5f}, "
                        f"{longitude:.5f}; confidence={row.get('confidence') or 'unknown'}, "
                        f"FRP={row.get('frp') or 'unknown'} MW."
                    ),
                    published_at=acquired_at,
                    language="en",
                    metadata=metadata,
                )
            )
        return tuple(items)
    except UnicodeDecodeError as exc:
        raise SourceFetchError("FIRMS response is not UTF-8 CSV", retryable=False) from exc


_ALLOWED_PRODUCTS = {
    "MODIS_NRT",
    "VIIRS_NOAA20_NRT",
    "VIIRS_NOAA21_NRT",
    "VIIRS_SNPP_NRT",
}


def _validate_area(value: str) -> str:
    if value == "world":
        return value
    parts = value.split(",")
    if len(parts) != 4:
        raise SourceFetchError(
            "FIRMS area must be 'world' or west,south,east,north", retryable=False
        )
    try:
        west, south, east, north = (float(part) for part in parts)
    except ValueError as exc:
        raise SourceFetchError("FIRMS area contains invalid coordinates", retryable=False) from exc
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise SourceFetchError("FIRMS area bounds are invalid", retryable=False)
    return ",".join(str(number) for number in (west, south, east, north))


class FirmsCSVAdapter:
    """Fetch NASA FIRMS CSV with a backend-only MAP_KEY and bounded response parsing."""

    BASE_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        map_key: str | None,
        user_agent: str = "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
        max_response_bytes: int = 50 * 1024 * 1024,
        max_rows: int = 120_000,
        pin_dns: bool = True,
        resolver=resolve_public_host,
    ) -> None:
        if max_response_bytes < 1 or max_rows < 1:
            raise ValueError("FIRMS response limits must be positive")
        self._client = client
        self._map_key = map_key.strip() if map_key else None
        self._user_agent = user_agent
        self._max_response_bytes = max_response_bytes
        self._max_rows = max_rows
        self._pin_dns = pin_dns
        self._resolver = resolver

    async def fetch(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        access_method: str = "rest",
        feed_format: str = "firms_csv",
        config: dict[str, Any] | None = None,
    ) -> FetchResult:
        if access_method != "rest" or feed_format != "firms_csv":
            raise SourceFetchError("FIRMS adapter received an unsupported endpoint format")
        if not self._map_key:
            raise SourceFetchError(
                "NASA FIRMS is not configured: set SATORY_FIRMS_MAP_KEY on the backend",
                retryable=False,
            )
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "firms.modaps.eosdis.nasa.gov"
            or parsed.path.rstrip("/") != "/api/area/csv"
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise SourceFetchError("FIRMS endpoint must use the official HTTPS CSV API base URL")
        options = config or {}
        product = str(options.get("product", "VIIRS_NOAA20_NRT"))
        if product not in _ALLOWED_PRODUCTS:
            raise SourceFetchError("Unsupported NASA FIRMS product", retryable=False)
        area = _validate_area(str(options.get("area", "world")))
        try:
            max_rows = int(options.get("max_rows", self._max_rows))
        except (TypeError, ValueError) as exc:
            raise SourceFetchError(
                "FIRMS max_rows must be a positive integer", retryable=False
            ) from exc
        if not 1 <= max_rows <= self._max_rows:
            raise SourceFetchError(
                "FIRMS max_rows exceeds the adapter safety limit", retryable=False
            )
        try:
            days = int(options.get("days", 1))
        except (TypeError, ValueError) as exc:
            raise SourceFetchError(
                "FIRMS days must be an integer from 1 to 5", retryable=False
            ) from exc
        if not 1 <= days <= 5:
            raise SourceFetchError("FIRMS days must be between 1 and 5", retryable=False)

        request_url = (
            f"{self.BASE_URL}/{quote(self._map_key, safe='')}/"
            f"{quote(product, safe='')}/{quote(area, safe=',.-')}/{days}"
        )
        headers = {"Accept": "text/csv", "User-Agent": self._user_agent}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        fetched_at = datetime.now(UTC)
        request_client = self._client
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(parsed.hostname, parsed.port or 443)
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
                "GET", request_url, headers=headers, follow_redirects=False
            ) as response:
                status = response.status_code
                response_headers = response.headers
                if 300 <= status < 400 and status != 304:
                    raise SourceFetchError(
                        "NASA FIRMS redirects are disabled",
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
                except httpx.HTTPStatusError:
                    raise SourceFetchError(
                        f"NASA FIRMS request failed with HTTP {status}",
                        status_code=status,
                        retryable=status in {408, 425, 429} or status >= 500,
                    ) from None
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            f"NASA FIRMS CSV exceeds the {self._max_response_bytes}-byte limit",
                            status_code=status,
                            retryable=False,
                        )
                    body.extend(chunk)
                raw_payload = bytes(body)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            # Do not expose request URLs: the MAP_KEY is a path segment.
            raise SourceFetchError(
                f"NASA FIRMS transport failed ({type(exc).__name__})",
                retryable=True,
            ) from None
        finally:
            if request_client is not self._client:
                await request_client.aclose()

        items = parse_firms_csv(raw_payload, source=product, max_rows=max_rows)
        return FetchResult(
            status="succeeded",
            http_status=status,
            fetched_at=fetched_at,
            items=items,
            raw_payload=raw_payload,
            etag=response_headers.get("ETag"),
            last_modified=response_headers.get("Last-Modified"),
            media_type=response_headers.get("Content-Type") or "text/csv",
        )
