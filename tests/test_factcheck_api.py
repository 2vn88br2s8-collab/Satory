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


def test_fact_check_source_catalog_exposes_policy_gate():
    class FakeResult:
        def mappings(self):
            return self

        def all(self):
            return [
                {
                    "name": "FactCheck.org",
                    "source_status": "candidate",
                    "country_code": "US",
                    "default_language": "en",
                    "feed_url": "https://www.factcheck.org/feed/",
                    "ingestion_enabled": False,
                    "policy_reviewed_at": None,
                    "raw_feed_storage_allowed": False,
                    "terms_url": "https://www.factcheck.org/copyright-policy/",
                    "robots_policy": "unknown",
                    "policy_note": "Notify publisher before republication.",
                }
            ]

    class FakeConnection:
        def execute(self, statement):
            assert "source_policy_versions" in str(statement)
            return FakeResult()

    app.dependency_overrides[get_request_context] = lambda: SimpleNamespace(
        user_id=uuid4(),
        connection=FakeConnection(),
    )
    client = TestClient(app)
    try:
        response = client.get("/api/v1/fact-check/sources")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["feed_url"] == "https://www.factcheck.org/feed/"
    assert item["ingestion_enabled"] is False
    assert item["policy_reviewed"] is False
    assert item["raw_feed_storage_allowed"] is False
    assert item["robots_policy"] == "unknown"


def test_claim_match_score_rewards_shared_specific_tokens_and_rejects_unrelated_text():
    exact = factcheck_api._claim_match_score(
        "Port of Odesa was closed", "Port of Odesa was closed"
    )
    partial = factcheck_api._claim_match_score(
        "Port of Odesa was closed after an incident",
        "Port of Odesa was closed",
    )
    unrelated = factcheck_api._claim_match_score(
        "Port of Odesa was closed",
        "Central bank cuts interest rates",
    )

    assert exact == 1.0
    assert 0.35 <= partial < exact
    assert unrelated == 0.0


def test_claim_match_candidates_keep_publisher_ratings_and_explain_similarity():
    reviews = [
        {
            "claim_text": "Port of Odesa was closed",
            "publisher_name": "Publisher A",
            "rating_text": "False",
            "review_date": "2026-12-20",
        },
        {
            "claim_text": "Central bank cuts interest rates",
            "publisher_name": "Publisher B",
            "rating_text": "True",
            "review_date": "2026-12-21",
        },
    ]

    matches = factcheck_api._match_claim_reviews(
        "Port of Odesa was closed after an incident", reviews
    )

    assert len(matches) == 1
    assert matches[0]["publisher_name"] == "Publisher A"
    assert matches[0]["rating_text"] == "False"
    assert matches[0]["match"]["method"] == "normalized_token_overlap_v1"
    assert matches[0]["match"]["meaning"] == "candidate_text_similarity_not_fact_confirmation"


def test_fact_check_match_endpoint_returns_candidates_not_a_verdict(monkeypatch):
    async def fake_search(**kwargs):
        assert kwargs["query"] == "Port of Odesa was closed"
        return {
            "claims": [
                {
                    "text": "Port of Odesa was closed",
                    "claimReview": [{
                        "title": "Port claim reviewed",
                        "url": "https://publisher.example/review",
                        "reviewDate": "2026-12-22",
                        "publisher": {"name": "Publisher A", "site": "publisher.example"},
                        "textualRating": "Unsubstantiated",
                    }],
                }
            ]
        }

    monkeypatch.setattr(
        factcheck_api,
        "get_settings",
        lambda: SimpleNamespace(google_fact_check_api_key=SecretStr("test-key")),
    )
    monkeypatch.setattr(factcheck_api, "_search_google_claims", fake_search)
    client = _client()
    try:
        response = client.get(
            "/api/v1/fact-check/match?q=Port%20of%20Odesa%20was%20closed"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["verdict"] is None
    assert payload["count"] == 1
    assert payload["items"][0]["rating_text"] == "Unsubstantiated"
    assert payload["items"][0]["match"]["score"] == 1.0


def test_publisher_disagreements_require_same_claim_and_explicit_opposite_labels():
    reviews = [
        {
            "claim_text": "The port was closed",
            "publisher_name": "Publisher A",
            "publisher_site": "a.example",
            "rating_text": "True",
        },
        {
            "claim_text": "The port was closed",
            "publisher_name": "Publisher B",
            "publisher_site": "b.example",
            "rating_text": "False",
        },
        {
            "claim_text": "The port was closed after an incident",
            "publisher_name": "Publisher C",
            "publisher_site": "c.example",
            "rating_text": "False",
        },
        {
            "claim_text": "The port was closed",
            "publisher_name": "Publisher D",
            "publisher_site": "d.example",
            "rating_text": "Misleading",
        },
    ]

    disagreements = factcheck_api._publisher_disagreements(reviews)

    assert len(disagreements) == 1
    assert disagreements[0]["meaning"] == (
        "opposing_explicit_publisher_labels_not_a_satory_verdict"
    )
    assert {item["publisher_name"] for item in disagreements[0]["items"]} == {
        "Publisher A",
        "Publisher B",
    }


def test_fact_check_event_endpoint_uses_existing_event_and_preserves_source_ratings(monkeypatch):
    event_id = uuid4()

    class FakeResult:
        def mappings(self):
            return self

        def first(self):
            return {
                "id": event_id,
                "title": "Port of Odesa was closed",
                "description": "The port was closed after an incident.",
            }

    class FakeConnection:
        def execute(self, statement, params):
            assert "osint.events" in str(statement)
            assert params["event_id"] == event_id
            return FakeResult()

    async def fake_search(**kwargs):
        assert "Port of Odesa" in kwargs["query"]
        return {
            "claims": [
                {
                    "text": "Port of Odesa was closed",
                    "claimReview": [
                        {
                            "title": "Publisher A review",
                            "url": "https://a.example/review",
                            "reviewDate": "2026-12-20",
                            "publisher": {"name": "Publisher A", "site": "a.example"},
                            "textualRating": "True",
                        },
                        {
                            "title": "Publisher B review",
                            "url": "https://b.example/review",
                            "reviewDate": "2026-12-21",
                            "publisher": {"name": "Publisher B", "site": "b.example"},
                            "textualRating": "False",
                        },
                    ],
                }
            ]
        }

    app.dependency_overrides[get_request_context] = lambda: SimpleNamespace(
        user_id=uuid4(),
        connection=FakeConnection(),
    )
    monkeypatch.setattr(
        factcheck_api,
        "get_settings",
        lambda: SimpleNamespace(google_fact_check_api_key=SecretStr("test-key")),
    )
    monkeypatch.setattr(factcheck_api, "_search_google_claims", fake_search)
    client = TestClient(app)
    try:
        response = client.get(f"/api/v1/fact-check/events/{event_id}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["verdict"] is None
    assert payload["count"] == 2
    assert len(payload["disagreements"]) == 1
    assert payload["items"][0]["rating_text"] in {"True", "False"}


def test_nuanced_publisher_ratings_are_not_forced_into_binary_polarity():
    assert factcheck_api._rating_direction("Mostly true") is None
    assert factcheck_api._rating_direction("Misleading") is None
    assert factcheck_api._rating_direction("Unsubstantiated") is None
