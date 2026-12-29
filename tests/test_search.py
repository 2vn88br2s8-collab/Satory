from types import SimpleNamespace

from fastapi.testclient import TestClient

import satory.main as main
from satory.search import PostgresSearchService


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows
        self.statement = None
        self.params = None

    def execute(self, statement, params):
        self.statement = str(statement)
        self.params = params
        return FakeResult(self.rows)


def test_search_service_uses_safe_websearch_query_and_bounds_limit():
    row = {
        "document_version_id": "version-1",
        "content_origin": "article_body",
        "policy_version_id": "policy-1",
        "excerpt": "A matching article chunk.",
    }
    connection = FakeConnection([row])

    results = PostgresSearchService().search(
        connection, "  quoted article  ", limit=500
    )

    assert results == [row]
    assert connection.params == {"query": "quoted article", "limit": 50}
    assert "websearch_to_tsquery" in connection.statement
    assert "article_fetch_result_id" in connection.statement
    assert "republish_full_text" in connection.statement
    assert "republish_summary" in connection.statement


def test_search_service_returns_empty_without_querying_for_blank_text():
    connection = FakeConnection([])

    assert PostgresSearchService().search(connection, "   ") == []
    assert connection.statement is None


def test_search_endpoint_requires_authentication():
    client = TestClient(main.app)

    response = client.get("/api/v1/search", params={"q": "article"})

    assert response.status_code == 401


def test_search_endpoint_uses_authenticated_request_connection(monkeypatch):
    row = {
        "document_version_id": "version-1",
        "content_origin": "article_body",
        "excerpt": "A matching article chunk.",
    }
    calls = []
    context = SimpleNamespace(connection=object())

    def fake_search(connection, query, *, limit):
        calls.append((connection, query, limit))
        return [row]

    monkeypatch.setattr(main.search_service, "search", fake_search)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/search",
            params={"q": "article evidence", "limit": 7},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 200
    assert response.json() == {
        "query": "article evidence",
        "mode": "lexical",
        "count": 1,
        "results": [row],
    }
    assert calls == [(context.connection, "article evidence", 7)]


def test_search_endpoint_rejects_invalid_limit(monkeypatch):
    context = SimpleNamespace(connection=object())
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/search",
            params={"q": "article", "limit": 100},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 422



def test_semantic_search_uses_pinned_model_and_vector_index():
    row = {
        "document_chunk_id": "chunk-1",
        "content_origin": "article_body",
        "policy_version_id": "policy-1",
    }
    connection = FakeConnection([row])
    vector = [1.0] + [0.0] * 1023

    results = PostgresSearchService().semantic_search(
        connection, vector, limit=8
    )

    assert results == [row]
    assert connection.params["limit"] == 8
    assert connection.params["query_vector"].startswith("[1,0,0")
    assert "BAAI/bge-m3@" in connection.statement
    assert "vector(1024)" in connection.statement


def test_semantic_search_rejects_wrong_vector_dimension():
    connection = FakeConnection([])

    try:
        PostgresSearchService().semantic_search(connection, [0.1, 0.2])
    except ValueError as exc:
        assert "1024 dimensions" in str(exc)
    else:
        raise AssertionError("Invalid query vector dimension was accepted")
    assert connection.statement is None


def test_hybrid_search_fuses_lexical_and_semantic_ranks(monkeypatch):
    service = PostgresSearchService()
    lexical_rows = [
        {"document_chunk_id": "chunk-a", "rank": 0.9, "content_origin": "article_body"},
        {"document_chunk_id": "chunk-b", "rank": 0.7, "content_origin": "feed_title_summary"},
    ]
    semantic_rows = [
        {"document_chunk_id": "chunk-a", "rank": 0.8, "content_origin": "article_body"},
        {"document_chunk_id": "chunk-c", "rank": 0.6, "content_origin": "article_body"},
    ]
    monkeypatch.setattr(service, "search", lambda *args, **kwargs: lexical_rows)
    monkeypatch.setattr(
        service, "semantic_search", lambda *args, **kwargs: semantic_rows
    )

    results = service.hybrid_search(
        FakeConnection([]), "article query", [1.0] + [0.0] * 1023, limit=3
    )

    assert [row["document_chunk_id"] for row in results] == [
        "chunk-a",
        "chunk-b",
        "chunk-c",
    ]
    assert results[0]["hybrid_score"] > results[1]["hybrid_score"]



def test_semantic_search_endpoint_fails_closed_without_inference_endpoint(monkeypatch):
    context = SimpleNamespace(connection=object())
    monkeypatch.setattr(main.settings, "embedding_endpoint", None)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/search",
            params={"q": "article evidence", "mode": "semantic"},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 503
    assert response.json() == {"detail": "semantic search is not configured"}



def test_semantic_search_endpoint_uses_configured_embedding_provider(monkeypatch):
    context = SimpleNamespace(connection=object())
    calls = []

    class FakeProvider:
        def __init__(self, client, endpoint, *, model_key, dimension, api_key):
            calls.append(("configured", endpoint, model_key, dimension, api_key))

        async def embed(self, texts):
            calls.append(("embed", list(texts)))
            return [[0.25] * 1024]

    def fake_semantic_search(connection, vector, *, limit):
        calls.append(("semantic", connection, len(vector), limit))
        return [{"document_chunk_id": "chunk-semantic"}]

    monkeypatch.setattr(main.settings, "embedding_endpoint", "http://tei:80")
    monkeypatch.setattr(main.settings, "embedding_model_key", main.BGE_M3_MODEL_KEY)
    monkeypatch.setattr(main.settings, "embedding_dimension", 1024)
    monkeypatch.setattr(main, "HttpEmbeddingProvider", FakeProvider)
    monkeypatch.setattr(main.search_service, "semantic_search", fake_semantic_search)
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/search",
            params={"q": "global shipping disruption", "mode": "semantic", "limit": 9},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 200
    assert response.json()["mode"] == "semantic"
    assert response.json()["results"] == [{"document_chunk_id": "chunk-semantic"}]
    assert calls[0][0:2] == ("configured", "http://tei:80")
    assert calls[1] == ("embed", ["global shipping disruption"])
    assert calls[2] == ("semantic", context.connection, 1024, 9)


def test_semantic_search_endpoint_rejects_unpinned_model_configuration(monkeypatch):
    context = SimpleNamespace(connection=object())
    monkeypatch.setattr(main.settings, "embedding_endpoint", "http://tei:80")
    monkeypatch.setattr(main.settings, "embedding_model_key", "unreviewed-model")
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/search",
            params={"q": "global shipping disruption", "mode": "semantic"},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 503
    assert response.json() == {
        "detail": "configured embedding model does not match the active vector index"
    }



def test_search_endpoint_rejects_whitespace_only_query_before_embedding(monkeypatch):
    context = SimpleNamespace(connection=object())
    monkeypatch.setattr(main.settings, "embedding_endpoint", "http://tei:80")
    main.app.dependency_overrides[main.get_request_context] = lambda: context
    try:
        response = TestClient(main.app).get(
            "/api/v1/search",
            params={"q": "   ", "mode": "semantic"},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 422
    assert response.json() == {
        "detail": "search query must contain non-whitespace characters"
    }
