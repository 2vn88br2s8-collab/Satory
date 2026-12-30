import asyncio

import httpx
import pytest

from satory.ingestion.models import SourceFetchError
from satory.overpass import (
    OverpassResponseCache,
    OverpassService,
    _bbox_text,
    _build_query,
)


def test_bbox_and_query_templates_are_bounded_and_fixed():
    assert _bbox_text(10, 20, 11, 21) == "20.0000,10.0000,21.0000,11.0000"
    query = _build_query("government-institutions", "20.00,10.00,21.00,11.00")
    assert '["office"="government"]' in query
    phone_query = _build_query("telephone-directory", "20.00,10.00,21.00,11.00")
    assert '["phone"]["name:en"]' in phone_query
    assert '["contact:phone"]["name:en"]' in phone_query
    assert "20.00,10.00,21.00,11.00" in query
    with pytest.raises(ValueError, match="Invalid bounding box"):
        _bbox_text(11, 20, 10, 21)
    with pytest.raises(ValueError, match="Unsupported"):
        _build_query("arbitrary-query", "20,10,21,11")



def test_server_cache_enforces_ttl_lru_and_byte_limits():
    now = [0.0]
    cache = OverpassResponseCache(
        ttl_seconds=10, max_entries=2, max_bytes=10, clock=lambda: now[0]
    )
    a = ({"id": "a"},)
    b = ({"id": "b"},)
    c = ({"id": "c"},)
    cache.set("a", a, 4)
    cache.set("b", b, 4)
    assert cache.get("a") == a
    cache.set("c", c, 4)
    assert cache.get("b") is None
    assert cache.get("a") == a
    cache.set("oversized", ({"id": "x"},), 11)
    assert cache.get("oversized") is None
    now[0] = 10.0
    assert cache.get("a") is None
    assert cache.get("c") is None



def test_phone_layer_filters_to_named_public_contacts_and_uses_shared_cache(monkeypatch):
    payload = {
        "elements": [
            {"id": 1, "tags": {"name": "Unclassified", "phone": "+100"}},
            {"id": 2, "tags": {"name": "Public Cafe", "amenity": "cafe", "phone": "+101"}},
            {
                "id": 3,
                "tags": {
                    "name": "Residential", "amenity": "cafe",
                    "phone": "+102", "building": "house",
                },
            },
            {
                "id": 4,
                "tags": {
                    "name": "Public Office", "office": "company", "contact:phone": "+103",
                },
            },
            {"id": 5, "tags": {"amenity": "cafe", "phone": "+104"}},
        ]
    }
    calls = []
    transport = httpx.MockTransport(
        lambda request: (
            calls.append(request)
            or httpx.Response(200, json=payload, request=request)
        )
    )
    monkeypatch.setattr("satory.overpass._PinnedHTTPTransport", lambda addresses: transport)

    async def resolver(host, port):
        assert host in {"overpass-api.de", "overpass.kumi.systems"}
        assert port == 443
        return ("203.0.113.10",)

    service = OverpassService(resolver=resolver)

    async def run():
        first = await service.fetch(
            "telephone-directory", west=10, south=20, east=11, north=21
        )
        second = await service.fetch(
            "telephone-directory", west=10, south=20, east=11, north=21
        )
        return first, second

    first, second = asyncio.run(run())
    assert [item["id"] for item in first.elements] == [2, 4]
    assert first.candidate_count == 2
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert len(calls) == 1



def test_overpass_rejects_worldwide_viewport_before_network():
    async def run():
        service = OverpassService(resolver=lambda *_: None)
        return await service.fetch(
            "telephone-directory", west=-180, south=-90, east=180, north=90
        )

    with pytest.raises(ValueError, match="Zoom in"):
        asyncio.run(run())



def test_overpass_rejects_oversized_response_without_caching(monkeypatch):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"x" * 20, request=request)
    )
    monkeypatch.setattr("satory.overpass._PinnedHTTPTransport", lambda addresses: transport)

    async def resolver(host, port):
        return ("203.0.113.10",)

    service = OverpassService(resolver=resolver, max_response_bytes=10)
    with pytest.raises(SourceFetchError, match="All approved Overpass endpoints failed"):
        asyncio.run(service.fetch(
            "government-institutions", west=10, south=20, east=11, north=21
        ))


def test_redis_overpass_cache_is_shared_between_instances_and_ttl_bounded():
    from satory.overpass import RedisOverpassResponseCache

    class FakeRedis:
        def __init__(self):
            self.values = {}
            self.expiries = {}
        def set(self, key, value, ex):
            self.values[key] = value
            self.expiries[key] = ex
        def get(self, key):
            return self.values.get(key)
        def delete(self, key):
            self.values.pop(key, None)

    client = FakeRedis()
    first = RedisOverpassResponseCache("redis://unused", client=client, ttl_seconds=90)
    second = RedisOverpassResponseCache("redis://unused", client=client, ttl_seconds=90)
    payload = ({"id": 42, "tags": {"name": "Public Office"}},)
    first.set("same-query", payload, 1)
    assert second.get("same-query") == payload
    assert next(iter(client.expiries.values())) == 90
    first.set("oversized", payload, 16 * 1024 * 1024 + 1)
    assert second.get("oversized") is None


def test_redis_overpass_cache_discards_oversized_and_malformed_values():
    from satory.overpass import RedisOverpassResponseCache

    class FakeRedis:
        def __init__(self, value):
            self.value = value
            self.deleted = []
        def get(self, key):
            return self.value
        def delete(self, key):
            self.deleted.append(key)

    oversized_client = FakeRedis(b" " * 33)
    oversized = RedisOverpassResponseCache(
        "redis://unused", client=oversized_client, max_bytes=32
    )
    assert oversized.get("oversized") is None
    assert oversized_client.deleted == [oversized._key("oversized")]

    malformed_client = FakeRedis(b"{not-json")
    malformed = RedisOverpassResponseCache(
        "redis://unused", client=malformed_client, max_bytes=32
    )
    assert malformed.get("malformed") is None
    assert malformed_client.deleted == [malformed._key("malformed")]

@pytest.mark.parametrize(
    "building",
    [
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
    ],
)
def test_phone_directory_excludes_residential_building_types(building):
    from satory.overpass import _is_public_phone_poi

    element = {
        "id": 99,
        "tags": {
            "name": "Residential contact",
            "amenity": "cafe",
            "phone": "+100",
            "building": building,
        },
    }
    assert _is_public_phone_poi(element) is False


def test_overpass_enforces_response_cap_while_streaming_without_content_length(monkeypatch):
    calls = []

    class OversizedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"x" * 11

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            stream=OversizedStream(),
            headers={"content-type": "application/json"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr("satory.overpass._PinnedHTTPTransport", lambda addresses: transport)

    async def resolver(host, port):
        return ("203.0.113.10",)

    service = OverpassService(resolver=resolver, max_response_bytes=10)
    with pytest.raises(SourceFetchError, match="All approved Overpass endpoints failed"):
        asyncio.run(
            service.fetch(
                "government-institutions", west=10, south=20, east=11, north=21
            )
        )

    assert len(calls) == 2

@pytest.mark.parametrize(
    "bounds",
    [
        (float("nan"), 20, 11, 21),
        (10, float("inf"), 11, 21),
        (10, 20, 10, 21),
        (10, 20, 11, 91),
        (-181, 20, 11, 21),
    ],
)
def test_bbox_rejects_non_finite_and_out_of_range_coordinates(bounds):
    with pytest.raises(ValueError):
        _bbox_text(*bounds)


def test_cache_replacement_keeps_byte_accounting_and_lru_consistent():
    cache = OverpassResponseCache(ttl_seconds=60, max_entries=2, max_bytes=11)
    cache.set("a", ({"id": 1},), 4)
    cache.set("b", ({"id": 2},), 4)
    cache.set("a", ({"id": 3},), 6)
    assert cache.get("a") == ({"id": 3},)
    cache.set("c", ({"id": 4},), 5)
    assert cache.get("b") is None
    assert cache.get("a") == ({"id": 3},)
    assert cache.get("c") == ({"id": 4},)


def test_overpass_fails_over_to_second_approved_endpoint(monkeypatch):
    requests = []
    first_transport = httpx.MockTransport(
        lambda request: (
            requests.append(request)
            or httpx.Response(503, request=request)
        )
    )
    second_transport = httpx.MockTransport(
        lambda request: (
            requests.append(request)
            or httpx.Response(200, json={"elements": [{"id": 7, "type": "node"}]}, request=request)
        )
    )

    def transport_factory(addresses):
        if addresses == ("203.0.113.1",):
            return first_transport
        return second_transport

    monkeypatch.setattr("satory.overpass._PinnedHTTPTransport", transport_factory)

    async def resolver(host, port):
        assert port == 443
        return ("203.0.113.1",) if host == "overpass-api.de" else ("203.0.113.2",)

    result = asyncio.run(
        OverpassService(resolver=resolver).fetch(
            "government-institutions", west=10, south=20, east=11, north=21
        )
    )
    assert [item["id"] for item in result.elements] == [7]
    assert result.cache_hit is False
    assert [request.url.host for request in requests] == [
        "overpass-api.de",
        "overpass.kumi.systems",
    ]
    assert all(request.method == "POST" for request in requests)



def test_phone_directory_excludes_residential_building_parts():
    from satory.overpass import _is_public_phone_poi

    element = {
        "id": 100,
        "tags": {
            "name": "Residential building part",
            "amenity": "cafe",
            "phone": "+100",
            "building:part": "house",
        },
    }
    assert _is_public_phone_poi(element) is False

@pytest.mark.parametrize(
    "restriction",
    [
        {"access": "private"},
        {"access": "no"},
        {"disused": "yes"},
        {"abandoned": "1"},
        {"demolished": "true"},
        {"removed": "yes"},
    ],
)
def test_phone_directory_excludes_private_and_inactive_contacts(restriction):
    from satory.overpass import _is_public_phone_poi

    element = {
        "id": 100,
        "tags": {
            "name": "Restricted or inactive contact",
            "amenity": "cafe",
            "phone": "+100",
            **restriction,
        },
    }
    assert _is_public_phone_poi(element) is False


def test_phone_directory_keeps_explicitly_public_active_contacts():
    from satory.overpass import _is_public_phone_poi

    element = {
        "id": 101,
        "tags": {
            "name": "Open public contact",
            "amenity": "cafe",
            "phone": "+101",
            "access": "yes",
            "disused": "no",
            "abandoned": "no",
            "demolished": "no",
            "removed": "no",
        },
    }
    assert _is_public_phone_poi(element) is True
