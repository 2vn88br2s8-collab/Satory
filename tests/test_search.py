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
