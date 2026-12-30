"""Bounded, server-side OpenStreetMap Overpass access for authenticated map clients."""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from redis.exceptions import RedisError

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import SourceFetchError

MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_ELEMENTS = 5_000
OVERPASS_ENDPOINTS = (
    ("overpass-api.de", "https://overpass-api.de/api/interpreter"),
    ("overpass.kumi.systems", "https://overpass.kumi.systems/api/interpreter"),
)

_LAYER_LIMITS = {
    "industrial-sites": 18.0,
    "government-institutions": 8.0,
    "places-and-landmarks": 3.0,
    "telephone-directory": 1.5,
}


@dataclass(frozen=True, slots=True)
class OverpassResult:
    elements: tuple[dict[str, Any], ...]
    cache_hit: bool
    truncated: bool
    candidate_count: int


@dataclass(slots=True)
class _CacheEntry:
    payload: tuple[dict[str, Any], ...]
    expires_at: float
    byte_size: int


class OverpassResponseCache:
    """Process-shared LRU cache bounded by TTL, entry count and serialized bytes."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 300,
        max_entries: int = 8,
        max_bytes: int = 16 * 1024 * 1024,
        clock=time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_entries < 1 or max_bytes < 1:
            raise ValueError("Overpass cache limits must be positive")
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._clock = clock
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._total_bytes = 0

    def get(self, key: str) -> tuple[dict[str, Any], ...] | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.expires_at <= self._clock():
            self._delete(key)
            return None
        self._entries.move_to_end(key)
        return entry.payload

    def set(
        self, key: str, payload: tuple[dict[str, Any], ...], byte_size: int
    ) -> None:
        if not key or byte_size <= 0 or byte_size > self._max_bytes:
            return
        self._delete(key)
        while (
            len(self._entries) >= self._max_entries
            or self._total_bytes + byte_size > self._max_bytes
        ):
            oldest = next(iter(self._entries), None)
            if oldest is None:
                break
            self._delete(oldest)
        self._entries[key] = _CacheEntry(
            payload=payload,
            expires_at=self._clock() + self._ttl,
            byte_size=byte_size,
        )
        self._total_bytes += byte_size

    def _delete(self, key: str) -> None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            self._total_bytes -= entry.byte_size


def _bbox_text(west: float, south: float, east: float, north: float) -> str:
    values = (west, south, east, north)
    if any(not isinstance(value, (int, float)) for value in values):
        raise ValueError("Bounding box coordinates must be numeric")
    if not all(map(lambda value: float("-inf") < value < float("inf"), values)):
        raise ValueError("Bounding box coordinates must be finite")
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("Invalid bounding box")
    return ",".join(f"{value:.4f}" for value in (south, west, north, east))


def _build_query(layer: str, bbox: str) -> str:
    if layer == "industrial-sites":
        return (
            "[out:json][timeout:20];("
            f'nwr["industrial"~"factory|oil|chemical|steel|cement|metal_processing|food|textile|electronics|machinery|paper|wood|brewery|refinery"]({bbox});'
            f'nwr["man_made"~"works|petroleum_well"]({bbox});'
            f'nwr["power"="plant"]({bbox}););out center tags;'
        )
    if layer == "government-institutions":
        return (
            "[out:json][timeout:25];("
            f'nwr["office"="government"]({bbox});'
            f'nwr["government"]({bbox});'
            f'nwr["building"~"government|government_office"]({bbox});'
            f'nwr["amenity"~"townhall|courthouse|police|fire_station"]({bbox});'
            f'nwr["diplomatic"~"embassy|consulate"]({bbox});'
            f'nwr["office"="diplomatic"]({bbox}););out center tags;'
        )
    if layer == "places-and-landmarks":
        return (
            "[out:json][timeout:25];("
            f'nwr["tourism"~"attraction|museum|gallery|viewpoint|zoo|theme_park|artwork|information"]({bbox});'
            f'nwr["historic"]({bbox});'
            f'nwr["amenity"~"library|theatre|arts_centre|community_centre|place_of_worship|marketplace|university|college|school|hospital"]({bbox});'
            f'nwr["leisure"~"park|garden|nature_reserve|stadium"]({bbox});'
            f'nwr["natural"~"peak|volcano|waterfall|cave_entrance|spring"]({bbox});'
            f'nwr["aeroway"="aerodrome"]({bbox});'
            f'nwr["railway"="station"]({bbox});'
            f'nwr["man_made"~"lighthouse|tower|water_tower"]({bbox}););out center tags;'
        )
    if layer == "telephone-directory":
        return (
            "[out:json][timeout:25];("
            f'nwr["phone"]["name"]({bbox});'
            f'nwr["phone"]["name:en"]({bbox});'
            f'nwr["contact:phone"]["name"]({bbox});'
            f'nwr["contact:phone"]["name:en"]({bbox}););out center tags;'
        )
    raise ValueError("Unsupported OpenStreetMap layer")


_RESIDENTIAL_BUILDING_TYPES = {
    "apartments",
    "bungalow",
    "cabin",
    "detached",
    "dormitory",
    "farm",
    "ger",
    "house",
    "houseboat",
    "residential",
    "semidetached_house",
    "static_caravan",
    "terrace",
}


def _is_public_phone_poi(element: dict[str, Any]) -> bool:
    tags = element.get("tags")
    if not isinstance(tags, dict):
        return False
    if not (tags.get("name") or tags.get("name:en")):
        return False
    if not (tags.get("phone") or tags.get("contact:phone")):
        return False
    if tags.get("access") in {"private", "no"}:
        return False
    if any(tags.get(key) in {"yes", "1", "true"} for key in (
        "disused", "abandoned", "demolished", "removed",
    )):
        return False
    if (
        tags.get("building") in _RESIDENTIAL_BUILDING_TYPES
        or tags.get("building:part") in _RESIDENTIAL_BUILDING_TYPES
    ):
        return False
    public_keys = {
        "amenity", "shop", "office", "tourism", "healthcare", "craft",
        "public_transport", "government", "diplomatic", "industrial",
        "power", "aeroway", "railway",
    }
    return any(tags.get(key) for key in public_keys)


class RedisOverpassResponseCache:
    """Cross-replica Overpass cache backed by the shared Redis service."""

    def __init__(self, redis_url: str, *, ttl_seconds: int = 300,
                 max_bytes: int = 16 * 1024 * 1024, client=None) -> None:
        import redis

        if ttl_seconds < 1 or max_bytes < 1:
            raise ValueError("Redis Overpass cache limits must be positive")
        self._client = client or redis.Redis.from_url(
            redis_url, decode_responses=False, socket_connect_timeout=2,
            socket_timeout=2, health_check_interval=30,
        )
        self._ttl = ttl_seconds
        self._max_bytes = max_bytes
        self._prefix = "satory:osm:v1:"

    def _key(self, key: str) -> str:
        import hashlib
        return self._prefix + hashlib.sha256(key.encode("utf-8")).hexdigest()

    def get(self, key: str) -> tuple[dict[str, Any], ...] | None:
        redis_key = self._key(key)
        raw = self._client.get(redis_key)
        if raw is None:
            return None
        # Treat an unexpectedly oversized Redis value as corrupt cache data.
        # This keeps deserialization bounded even if the cache was populated
        # by an older or misconfigured writer.
        if len(raw) > self._max_bytes:
            self._client.delete(redis_key)
            return None
        try:
            payload = json.loads(raw)
        except (TypeError, UnicodeDecodeError, json.JSONDecodeError):
            self._client.delete(redis_key)
            return None
        if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
            self._client.delete(redis_key)
            return None
        return tuple(payload)

    def set(self, key: str, payload: tuple[dict[str, Any], ...], byte_size: int) -> None:
        if not key or byte_size <= 0 or byte_size > self._max_bytes:
            return
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        if len(encoded) <= self._max_bytes:
            self._client.set(self._key(key), encoded, ex=self._ttl)


class OverpassService:
    """Fetch reviewed OSM query templates; never accepts arbitrary URLs or QL."""

    def __init__(
        self,
        *,
        cache: OverpassResponseCache | None = None,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("Overpass response limit must be positive")
        self.cache = cache or OverpassResponseCache()
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes

    async def fetch(
        self, layer: str, *, west: float, south: float, east: float, north: float
    ) -> OverpassResult:
        max_width = _LAYER_LIMITS.get(layer)
        if max_width is None:
            raise ValueError("Unsupported OpenStreetMap layer")
        bbox = _bbox_text(west, south, east, north)
        if east - west > max_width or north - south > max_width:
            raise ValueError(f"Zoom in to a regional view of at most {max_width:g} degrees")
        query = _build_query(layer, bbox)
        cache_key = layer + ":" + bbox + ":" + query
        try:
            cached = self.cache.get(cache_key)
        except RedisError:
            cached = None
        cache_hit = cached is not None
        if cached is None:
            cached = await self._fetch_query(query)
            byte_size = len(json.dumps(cached, ensure_ascii=False, separators=(",", ":")).encode())
            try:
                self.cache.set(cache_key, cached, byte_size)
            except RedisError:
                pass

        if layer == "telephone-directory":
            eligible = tuple(item for item in cached if _is_public_phone_poi(item))
        else:
            eligible = cached
        return OverpassResult(
            elements=eligible[:MAX_ELEMENTS],
            cache_hit=cache_hit,
            truncated=len(eligible) > MAX_ELEMENTS,
            candidate_count=len(eligible),
        )

    async def _fetch_query(self, query: str) -> tuple[dict[str, Any], ...]:
        last_error: Exception | None = None
        for hostname, endpoint in OVERPASS_ENDPOINTS:
            client: httpx.AsyncClient | None = None
            try:
                addresses = await self._resolver(hostname, 443)
                client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(35.0, connect=5.0),
                )
                async with client.stream(
                    "POST",
                    endpoint,
                    content=urlencode({"data": query}),
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                        "Accept": "application/json",
                        "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                    },
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise SourceFetchError("Overpass redirects are disabled", retryable=False)
                    response.raise_for_status()
                    declared = response.headers.get("content-length")
                    if (
                        declared
                        and declared.isdecimal()
                        and int(declared) > self._max_response_bytes
                    ):
                        raise SourceFetchError(
                            "Overpass response exceeds the 8 MiB limit", retryable=False
                        )
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > self._max_response_bytes:
                            raise SourceFetchError(
                                "Overpass response exceeds the 8 MiB limit", retryable=False
                            )
                        body.extend(chunk)
                try:
                    payload = json.loads(body)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise SourceFetchError(
                        "Overpass returned invalid JSON", retryable=False
                    ) from exc
                elements = payload.get("elements") if isinstance(payload, dict) else None
                if not isinstance(elements, list) or any(
                    not isinstance(item, dict) for item in elements
                ):
                    raise SourceFetchError(
                        "Overpass returned an invalid element collection", retryable=False
                    )
                return tuple(elements)
            except Exception as exc:
                last_error = exc
            finally:
                if client is not None:
                    await client.aclose()
        raise SourceFetchError("All approved Overpass endpoints failed") from last_error
