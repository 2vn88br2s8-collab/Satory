import pytest

from satory.ingestion.content_policy import is_approved_content_url, normalize_content_hosts


def test_normalize_content_hosts_is_exact_and_deterministic():
    assert normalize_content_hosts(["News.Example.org.", "news.example.org"]) == (
        "news.example.org",
    )


@pytest.mark.parametrize(
    "host",
    [
        "",
        "*.example.org",
        "https://example.org",
        "example.org/path",
        "example.org:8443",
        "127.0.0.1",
        "[::1]",
        "-invalid.example",
    ],
)
def test_rejects_unsafe_or_non_exact_hosts(host):
    with pytest.raises(ValueError):
        normalize_content_hosts([host])


def test_exact_approved_host_is_accepted():
    assert is_approved_content_url(
        "https://news.example.org/article/123",
        ["news.example.org"],
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://news.example.org/article",
        "https://sub.news.example.org/article",
        "https://news.example.org.evil.test/article",
        "https://user:pass@news.example.org/article",
        "https://news.example.org:8443/article",
        "https://127.0.0.1/article",
        "file:///etc/passwd",
        "not a url",
    ],
)
def test_rejects_urls_outside_approved_policy(url):
    assert not is_approved_content_url(url, ["news.example.org"])
