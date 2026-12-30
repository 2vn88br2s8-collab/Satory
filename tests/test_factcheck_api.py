from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr

from satory import factcheck_api
from satory.auth import get_request_context
from satory.main import app


def _client():
    app.dependency_overrides[get_request_context] = lambda: SimpleNamespace(
        user_id=uuid4(),
        connection=object(),
    )
    return TestClient(app)


def test_fact_check_search_preserves_independent_publisher_rating(monkeypatch):
    async def fake_search(**kwargs):
        assert kwargs["query"] == "port closure"
        assert kwargs["publisher_site"] is None
        return {
            "claims": [
                {
                    "text": "A port was closed",
                    "claimant": "Public official",
                    "claimDate": "2026-12-20",
                    "claimReview": [
                        {
                            "title": "Review of port closure claim",
                            "url": "https://factcheck.example/review",
                            "reviewDate": "2026-12-22",
                            "publisher": {
                                "name": "Independent Fact Check",
                                "site": "factcheck.example",
                            },
                            "textualRating": "Misleading",
                            "languageCode": "en",
                        }
                    ],
                }
            ],
            "nextPageToken": "next",
        }

    monkeypatch.setattr(
        factcheck_api,
        "get_settings",
        lambda: SimpleNamespace(google_fact_check_api_key=SecretStr("test-key")),
    )
    monkeypatch.setattr(factcheck_api, "_search_google_claims", fake_search)
    client = _client()
    try:
        response = client.get("/api/v1/fact-check/search?q=port%20closure")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert payload["items"][0]["publisher_name"] == "Independent Fact Check"
    assert payload["items"][0]["rating_text"] == "Misleading"
    assert payload["verdict"] is None
    assert payload["next_page_token"] == "next"


def test_fact_check_search_requires_query_or_publisher():
    client = _client()
    try:
        response = client.get("/api/v1/fact-check/search")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 422


def test_fact_check_search_rejects_publisher_url_instead_of_hostname():
    client = _client()
    try:
        response = client.get(
            "/api/v1/fact-check/search?publisher_site=https%3A%2F%2Fexample.org%2Fpath"
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 422


def test_fact_check_search_fails_closed_without_api_key(monkeypatch):
    monkeypatch.setattr(
        factcheck_api,
        "get_settings",
        lambda: SimpleNamespace(google_fact_check_api_key=None),
    )
    client = _client()
    try:
        response = client.get("/api/v1/fact-check/search?q=some%20claim")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
