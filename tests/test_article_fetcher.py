from contextlib import asynccontextmanager

import pytest

from satory.ingestion.article_fetcher import ContentFetchPolicy, PolicyAwareArticleFetcher


class FakeResponse:
    def __init__(self, status_code=200, headers=None, body=b""):
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self.is_redirect = 300 <= status_code < 400
        self.encoding = "utf-8"

    async def aiter_bytes(self):
        yield self._body


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    @asynccontextmanager
    async def stream(self, method, url, follow_redirects=False, timeout=None):
        self.urls.append(url)
        yield self.responses.pop(0)


async def allow_public_test_host(*_):
    return None


def make_policy(**overrides):
    values = {
        "allow_full_text_storage": True,
        "allowed_content_hosts": ("news.example.org",),
        "robots_policy": "allow",
        "max_bytes": 100_000,
        "max_redirects": 2,
    }
    values.update(overrides)
    return ContentFetchPolicy(**values)


@pytest.mark.asyncio
async def test_denied_by_default_does_not_make_network_request():
    client = FakeClient([])
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(PermissionError):
        await fetcher.fetch(
            "https://news.example.org/story",
            make_policy(allow_full_text_storage=False),
        )
    assert client.urls == []


@pytest.mark.asyncio
async def test_redirect_to_unapproved_host_is_rejected_before_request():
    client = FakeClient(
        [
            FakeResponse(200, {"content-type": "text/plain"}, b"User-agent: *\\nAllow: /"),
            FakeResponse(302, {"location": "https://evil.example/story"}),
        ]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(ValueError, match="approved HTTPS host"):
        await fetcher.fetch("https://news.example.org/story", make_policy())
    assert client.urls == ["https://news.example.org/robots.txt", "https://news.example.org/story"]


@pytest.mark.asyncio
async def test_robots_disallow_blocks_article_request():
    client = FakeClient(
        [FakeResponse(200, {"content-type": "text/plain"}, b"User-agent: *\\nDisallow: /")]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(PermissionError, match="robots.txt"):
        await fetcher.fetch("https://news.example.org/story", make_policy())
    assert len(client.urls) == 1


@pytest.mark.asyncio
async def test_robots_404_is_treated_as_no_robots_file():
    client = FakeClient(
        [
            FakeResponse(404),
            FakeResponse(200, {"content-type": "text/html"}, (
                b"<html><body><article><h1>Headline</h1>"
                b"<p>This is a sufficiently long article body for extraction tests.</p>"
                b"</article></body></html>"
            )),
        ]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    article = await fetcher.fetch("https://news.example.org/story", make_policy())
    assert article.canonical_url == "https://news.example.org/story"
    assert article.sha256
    assert article.text


@pytest.mark.asyncio
async def test_oversized_robots_response_is_rejected():
    client = FakeClient(
        [FakeResponse(200, {"content-length": "300000"}, b"")]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(ValueError, match="size limit"):
        await fetcher.fetch("https://news.example.org/story", make_policy(max_bytes=1000))


@pytest.mark.asyncio
async def test_private_dns_destination_is_rejected():
    async def resolver(*_):
        raise ValueError("Article host resolves to a non-public IP address")

    client = FakeClient([])
    fetcher = PolicyAwareArticleFetcher(client, resolver=resolver)
    with pytest.raises(ValueError, match="non-public"):
        await fetcher.fetch("https://news.example.org/story", make_policy())
    assert client.urls == []
