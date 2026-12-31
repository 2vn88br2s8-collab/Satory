import pytest

from satori.shadow_url import ShadowDestinationError, validate_onion_url


VALID_HOST = "a" * 56 + ".onion"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"http://{VALID_HOST}", f"http://{VALID_HOST}/"),
        (f"https://{VALID_HOST}/path?q=one#section", f"https://{VALID_HOST}/path?q=one#section"),
        (f"HTTPS://{VALID_HOST}:443/a", f"https://{VALID_HOST}:443/a"),
    ],
)
def test_valid_v3_onion_urls_are_normalized(url: str, expected: str) -> None:
    assert validate_onion_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://example.com/",
        "https://" + "a" * 55 + ".onion/",
        "https://" + "a" * 56 + ".onion.evil/",
        "https://user@" + VALID_HOST + "/",
        "https://user:pass@" + VALID_HOST + "/",
        "https://" + VALID_HOST + ":8080/",
        "ftp://" + VALID_HOST + "/",
        "file:///etc/passwd",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://" + VALID_HOST + ". /",
        "https://" + VALID_HOST + "/\\\\@example.com",
        " https://" + VALID_HOST + "/",
        "https://" + VALID_HOST + "/\n",
    ],
)
def test_unsafe_or_non_onion_urls_are_rejected(url: str) -> None:
    with pytest.raises(ShadowDestinationError):
        validate_onion_url(url)


def test_oversized_url_is_rejected() -> None:
    with pytest.raises(ShadowDestinationError):
        validate_onion_url(f"https://{VALID_HOST}/" + "x" * 2048)
