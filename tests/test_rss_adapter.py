import asyncio

import httpx
import pytest

from satory.ingestion.models import SourceFetchError
from satory.ingestion.rss import RSSAdapter


RSS_XML = b"""<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <title>Example feed</title>
    <language>en</language>
    <item>
      <guid>story-1</guid>
      <title>Example event</title>
      <link>https://example.org/story-1</link>
      <pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate>
      <description>Example summary</description>
    </item>
  </channel>
</rss>
"""


def test_rss_adapter_parses_feed_and_conditional_headers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["If-None-Match"] == '"etag-1"'
        assert request.headers["If-Modified-Since"] == "Mon, 28 Dec 2026 10:00:00 GMT"
        return httpx.Response(
            200,
            content=RSS_XML,
            headers={"ETag": '"etag-2"', "Last-Modified": "Tue, 29 Dec 2026 10:00:00 GMT"},
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client).fetch(
                "https://example.org/feed.xml",
                etag='"etag-1"',
                last_modified="Mon, 28 Dec 2026 10:00:00 GMT",
            )

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert result.http_status == 200
    assert result.etag == '"etag-2"'
    assert len(result.items) == 1
    assert result.items[0].external_id == "story-1"
    assert result.items[0].canonical_url == "https://example.org/story-1"
    assert result.items[0].title == "Example event"
    assert result.items[0].language == "en"
    assert result.items[0].published_at is not None


def test_rss_adapter_handles_not_modified_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(304, headers={"ETag": '"same"'}, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client).fetch("https://example.org/feed.xml", etag='"old"')

    result = asyncio.run(run())
    assert result.status == "not_modified"
    assert result.items == ()
    assert result.raw_payload is None
    assert result.etag == '"same"'


def test_rss_adapter_marks_server_errors_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client).fetch("https://example.org/feed.xml")

    with pytest.raises(SourceFetchError) as error:
        asyncio.run(run())

    assert error.value.status_code == 503
    assert error.value.retryable is True


def test_rss_adapter_rejects_malformed_xml() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<rss><channel>", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client).fetch("https://example.org/feed.xml")

    with pytest.raises(SourceFetchError, match="valid XML"):
        asyncio.run(run())


def test_atom_adapter_parses_namespaced_feed() -> None:
    atom_xml = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xml:lang="uk">
      <title>Atom feed</title>
      <entry>
        <id>atom-1</id>
        <title>Подія</title>
        <link href="https://example.org/atom-1" rel="alternate" />
        <updated>2026-12-29T12:30:00Z</updated>
        <summary>Короткий опис</summary>
      </entry>
    </feed>
    """.encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=atom_xml, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client).fetch("https://example.org/atom.xml")

    result = asyncio.run(run())
    assert len(result.items) == 1
    assert result.items[0].external_id == "atom-1"
    assert result.items[0].canonical_url == "https://example.org/atom-1"
    assert result.items[0].language == "uk"
    assert result.items[0].published_at is not None


def test_rss_adapter_rejects_oversized_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<rss>too long</rss>", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client, max_response_bytes=8).fetch(
                "https://example.org/feed.xml"
            )

    with pytest.raises(SourceFetchError, match="exceeds"):
        asyncio.run(run())
