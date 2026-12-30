from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from satory.auth import get_request_context
from satory.main import app


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Connection:
    def __init__(self, rows, lineage_rows=None):
        self.rows = rows
        self.lineage_rows = lineage_rows or []
        self.statement = ""
        self.statements = []
        self.parameters = None
        self.parameter_history = []

    def execute(self, statement, parameters):
        statement_text = str(statement)
        self.statements.append(statement_text)
        self.statement = "\\n".join(self.statements)
        self.parameters = parameters
        self.parameter_history.append(parameters)
        if "osint.source_lineage" in statement_text:
            return _Result(self.lineage_rows)
        if "WITH linked_documents AS" in statement_text:
            offset = parameters.get("offset", 0)
            fetch_limit = parameters.get("fetch_limit", len(self.rows))
            page_rows = self.rows[offset:offset + fetch_limit]
            if not page_rows and self.rows:
                page_rows = [{
                    "event_id": self.rows[0]["event_id"],
                    "event_title": self.rows[0].get("event_title"),
                    "document_version_id": None,
                    "source_id": None,
                }]
            return _Result(page_rows)
        return _Result(self.rows)


def _client(rows=None, lineage_rows=None):
    connection = _Connection(rows or [], lineage_rows)
    app.dependency_overrides[get_request_context] = lambda: SimpleNamespace(
        connection=connection
    )
    return TestClient(app), connection


def test_news_feed_preserves_source_and_geolocation_provenance():
    source_id = uuid4()
    event_id = uuid4()
    geometry = {"type": "Point", "coordinates": [30.7, 46.48]}
    row = {
        "event_id": event_id,
        "event_title": "Port infrastructure incident",
        "event_description": "Reported event summary",
        "event_type": "geospatial_event",
        "event_status": "open",
        "occurred_from": datetime(2026, 12, 30, tzinfo=UTC),
        "occurred_to": None,
        "document_version_id": uuid4(),
        "article_title": "Original report",
        "article_summary": "Source summary",
        "language": "en",
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
        "source_url": "https://example.org/report",
        "source_id": source_id,
        "source_name": "Example public source",
        "country_code": "UA",
        "reliability_grade": "B",
        "event_metadata": {"method": "source_geojson"},
        "geometry": geometry,
        "location_role": "event_site",
        "precision_level": "source_coordinate",
        "accuracy_m": 100,
    }
    client, connection = _client([row])
    try:
        response = client.get("/api/v1/news/events?geolocated_only=true&country_code=UA")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    item = payload["items"][0]
    assert item["event_id"] == str(event_id)
    assert item["source"]["id"] == str(source_id)
    assert item["source"]["url"] == "https://example.org/report"
    assert item["location"]["geometry"] == geometry
    assert item["location"]["precision"] == "source_coordinate"
    assert connection.parameters["geolocated_only"] is True
    assert "osint.event_locations" in connection.statement


def test_news_feed_rejects_partial_bounding_box():
    client, _ = _client()
    try:
        response = client.get("/api/v1/news/events?west=20&south=40")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 422


def test_news_feed_rejects_reversed_time_range():
    client, _ = _client()
    try:
        response = client.get(
            "/api/v1/news/events?start_at=2026-12-30T00:00:00Z&end_at=2026-12-29T00:00:00Z"
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 422


def test_news_feed_applies_source_and_viewport_filters():
    client, connection = _client()
    try:
        response = client.get(
            "/api/v1/news/events?source=Public%20Radio&west=20&south=40&east=35&north=55"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert connection.parameters["source"] == "Public Radio"
    assert connection.parameters["west"] == 20
    assert connection.parameters["north"] == 55
    assert "ST_Intersects" in connection.statement
    assert "s.name ILIKE" in connection.statement


def test_event_source_coverage_counts_distinct_publishers_and_keeps_provenance():
    event_id = uuid4()
    source_a = uuid4()
    source_b = uuid4()
    publisher_a = uuid4()
    publisher_b = uuid4()
    rows = [
        {
            "event_id": event_id,
            "event_title": "Port infrastructure incident",
            "document_version_id": uuid4(),
            "article_title": "Initial report",
            "published_at": datetime(2026, 12, 30, tzinfo=UTC),
            "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
            "source_url": "https://a.example/report",
            "source_id": source_a,
            "source_name": "A feed",
            "publisher_id": publisher_a,
            "publisher_name": "Publisher A",
            "country_code": "UA",
            "reliability_grade": "B",
            "relation_type": "reports",
            "relevance": 0.9,
        },
        {
            "event_id": event_id,
            "event_title": "Port infrastructure incident",
            "document_version_id": uuid4(),
            "article_title": "Follow-up report",
            "published_at": datetime(2026, 12, 30, 2, tzinfo=UTC),
            "captured_at": datetime(2026, 12, 30, 3, tzinfo=UTC),
            "source_url": "https://b.example/update",
            "source_id": source_b,
            "source_name": "B feed",
            "publisher_id": publisher_b,
            "publisher_name": "Publisher B",
            "country_code": "GB",
            "reliability_grade": "A",
            "relation_type": "updates",
            "relevance": 0.8,
        },
    ]
    rows.append({**rows[0], "relation_type": "corrects", "relevance": 0.95})
    client, connection = _client(rows)
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["publication_count"] == 2
    assert payload["source_count"] == 2
    assert payload["publisher_count"] == 2
    assert payload["items"][0]["source"]["publisher_name"] == "Publisher A"
    assert set(payload["items"][0]["relation_types"]) == {"reports", "corrects"}
    assert "event_documents" in connection.statement
    assert "current_version_id" in connection.statement
    assert "не подтверждает истинность" in payload["interpretation"]


def test_event_source_coverage_returns_recorded_lineage_edges_without_inference():
    event_id = uuid4()
    child_id = uuid4()
    parent_id = uuid4()
    rows = [{
        "event_id": event_id,
        "event_title": "Reported incident",
        "document_version_id": child_id,
        "article_title": "Republished report",
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
        "source_url": "https://child.example/report",
        "source_id": uuid4(),
        "source_name": "Child outlet",
        "publisher_id": uuid4(),
        "publisher_name": "Child publisher",
        "country_code": "UA",
        "reliability_grade": "B",
        "relation_type": "reports",
        "relevance": 0.9,
        "content_sha256": None,
    }]
    lineage_rows = [{
        "child_document_version_id": child_id,
        "child_title": "Republished report",
        "child_url": "https://child.example/report",
        "child_source_name": "Child outlet",
        "parent_document_version_id": parent_id,
        "parent_title": "Original statement",
        "parent_url": "https://parent.example/original",
        "parent_source_name": "Original publisher",
        "lineage_type": "republication",
        "confidence": 0.98,
        "method": "publisher_attribution",
        "created_at": datetime(2026, 12, 30, 2, tzinfo=UTC),
    }]
    client, connection = _client(rows, lineage_rows)
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    edge = payload["provenance_edges"][0]
    assert edge["child_document_version_id"] == str(child_id)
    assert edge["parent_document_version_id"] == str(parent_id)
    assert edge["relation_type"] == "republication"
    assert edge["method"] == "publisher_attribution"
    assert edge["origin_status"] == "unknown"
    assert payload["provenance_edge_limit"] == 200
    assert connection.parameters["document_version_ids"] == [child_id]
    assert "osint.source_lineage" in connection.statement
    assert "LEFT JOIN LATERAL" in connection.statement
    assert "ORDER BY candidate_dv.captured_at DESC" in connection.statement
    assert "LIMIT 1" in connection.statement

def test_event_source_coverage_returns_404_for_unknown_event():
    event_id = uuid4()
    client, _ = _client()
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 404


def test_event_source_coverage_groups_exact_content_hashes_without_claiming_origin():
    event_id = uuid4()
    content_hash = bytes.fromhex("ab" * 32)
    rows = []
    for suffix in ("a", "b"):
        rows.append({
            "event_id": event_id,
            "event_title": "Shared event",
            "document_version_id": uuid4(),
            "article_title": f"Report {suffix}",
            "published_at": datetime(2026, 12, 30, tzinfo=UTC),
            "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
            "source_url": f"https://{suffix}.example/report",
            "source_id": uuid4(),
            "source_name": f"Feed {suffix}",
            "publisher_id": uuid4(),
            "publisher_name": f"Publisher {suffix}",
            "country_code": "UA",
            "reliability_grade": "B",
            "relation_type": "reports",
            "relevance": 0.9,
            "content_sha256": content_hash,
        })
    client, connection = _client(rows)
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["exact_duplicate_group_count"] == 1
    group = payload["duplicate_groups"][0]
    assert group["method"] == "exact_extracted_content_sha256"
    assert group["publication_count"] == 2
    assert group["source_count"] == 2
    assert group["publisher_count"] == 2
    assert group["origin_status"] == "unknown"
    assert all(item["origin_status"] == "unknown" for item in payload["items"])
    assert "article_content_fingerprint" in connection.statement


def test_event_source_coverage_surfaces_similar_headlines_as_unverified_candidates():
    event_id = uuid4()
    rows = []
    titles = [
        "Regional authorities announce emergency closure of the central bridge",
        "Regional authorities announce emergency closure of the central bridge today",
    ]
    for index, title in enumerate(titles):
        rows.append({
            "event_id": event_id,
            "event_title": "Bridge closure",
            "document_version_id": uuid4(),
            "article_title": title,
            "published_at": datetime(2026, 12, 30, index, tzinfo=UTC),
            "captured_at": datetime(2026, 12, 30, index, tzinfo=UTC),
            "source_url": f"https://{index}.example/report",
            "source_id": uuid4(),
            "source_name": f"Feed {index}",
            "publisher_id": uuid4(),
            "publisher_name": f"Publisher {index}",
            "country_code": "UA",
            "reliability_grade": "B",
            "relation_type": "reports",
            "relevance": 0.9,
            "content_sha256": None,
        })
    client, _ = _client(rows)
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    candidates = response.json()["probable_headline_candidates"]
    assert len(candidates) == 1
    assert candidates[0]["method"] == "normalized_headline_similarity_v1"
    assert candidates[0]["origin_status"] == "unknown"


def test_event_source_coverage_does_not_flag_short_headlines():
    from satory.news_api import _probable_headline_candidates

    base = {
        "document_version_id": str(uuid4()),
        "title": "Short headline",
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "source": {"publisher_id": str(uuid4()), "id": str(uuid4()), "publisher_name": "A"},
    }
    other = {
        **base,
        "document_version_id": str(uuid4()),
        "source": {"publisher_id": str(uuid4()), "id": str(uuid4()), "publisher_name": "B"},
    }
    assert _probable_headline_candidates([base, other]) == []


def test_probable_headline_candidates_excludes_exact_hashes_and_oversized_titles():
    from satory.news_api import _probable_headline_candidates

    title = "Regional authorities announce emergency closure of the central bridge"
    base = {
        "document_version_id": str(uuid4()),
        "title": title,
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "content_fingerprint": "same-content",
        "source": {"publisher_id": str(uuid4()), "id": str(uuid4()), "publisher_name": "A"},
    }
    exact = {
        **base,
        "document_version_id": str(uuid4()),
        "source": {"publisher_id": str(uuid4()), "id": str(uuid4()), "publisher_name": "B"},
    }
    assert _probable_headline_candidates([base, exact]) == []

    oversized = {
        **base,
        "title": title + " " + ("additional context " * 40),
        "content_fingerprint": None,
        "source": {"publisher_id": str(uuid4()), "id": str(uuid4()), "publisher_name": "C"},
    }
    ordinary = {
        **base,
        "content_fingerprint": None,
        "source": {"publisher_id": str(uuid4()), "id": str(uuid4()), "publisher_name": "D"},
    }
    assert _probable_headline_candidates([oversized, ordinary]) == []


def test_event_source_coverage_reports_truncated_provenance_edges():
    event_id = uuid4()
    child_id = uuid4()
    rows = [{
        "event_id": event_id,
        "event_title": "Reported incident",
        "document_version_id": child_id,
        "article_title": "Republished report",
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
        "source_url": "https://child.example/report",
        "source_id": uuid4(),
        "source_name": "Child outlet",
        "publisher_id": uuid4(),
        "publisher_name": "Child publisher",
        "country_code": "UA",
        "reliability_grade": "B",
        "relation_type": "reports",
        "relevance": 0.9,
        "content_sha256": None,
    }]
    lineage_rows = [{
        "child_document_version_id": child_id,
        "child_title": "Republished report",
        "child_url": "https://child.example/report",
        "child_source_name": "Child outlet",
        "parent_document_version_id": None,
        "parent_title": None,
        "parent_url": None,
        "parent_source_name": None,
        "lineage_type": "republication",
        "confidence": 0.7,
        "method": "automated",
        "created_at": datetime(2026, 12, 30, 2, tzinfo=UTC),
    } for _ in range(201)]
    client, connection = _client(rows, lineage_rows)
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["provenance_edges"]) == 200
    assert payload["provenance_edges_truncated"] is True
    assert payload["provenance_edge_limit"] == 200
    assert "LIMIT 201" in connection.statement


def test_event_source_coverage_limits_unique_publications_and_signals_partial_coverage():
    event_id = uuid4()
    rows = []
    for index in range(3):
        rows.append({
            "event_id": event_id,
            "event_title": "Reported incident",
            "document_version_id": uuid4(),
            "article_title": f"Report {index}",
            "published_at": datetime(2026, 12, 30, index, tzinfo=UTC),
            "captured_at": datetime(2026, 12, 30, index, tzinfo=UTC),
            "source_url": f"https://{index}.example/report",
            "source_id": uuid4(),
            "source_name": f"Outlet {index}",
            "publisher_id": uuid4(),
            "publisher_name": f"Publisher {index}",
            "country_code": "UA",
            "reliability_grade": "B",
            "relation_types": ["reports"],
            "relevance": 0.9,
            "content_sha256": None,
        })
    client, connection = _client(rows)
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage?limit=2")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["publication_count"] == 2
    assert payload["item_limit"] == 2
    assert payload["items_truncated"] is True
    assert payload["coverage_truncated"] is True
    assert payload["analysis_scope"] == "returned_subset"
    assert payload["analysis_is_complete"] is False
    assert payload["page_offset"] == 0
    assert payload["previous_offset"] is None
    assert payload["next_offset"] == 2
    assert len(payload["items"]) == 2
    assert any(
        parameters.get("fetch_limit") == 3 for parameters in connection.parameter_history
    )
    assert "WITH linked_documents AS" in connection.statement
    assert "GROUP BY ed.document_version_id" in connection.statement
    assert "array_agg(DISTINCT ed.relation_type)" in connection.statement
    assert "OFFSET :offset" in connection.statement
    assert any(parameters.get("offset") == 0 for parameters in connection.parameter_history)
    assert "linked_d.current_version_id = linked_dv.id" in connection.statement
    assert "linked_d.status = 'active'" in connection.statement
    assert "linked_s.status = 'active'" in connection.statement


def test_event_source_coverage_marks_complete_result_when_within_limit():
    event_id = uuid4()
    row = {
        "event_id": event_id,
        "event_title": "Reported incident",
        "document_version_id": uuid4(),
        "article_title": "One report",
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
        "source_url": "https://one.example/report",
        "source_id": uuid4(),
        "source_name": "One outlet",
        "publisher_id": uuid4(),
        "publisher_name": "One publisher",
        "country_code": "UA",
        "reliability_grade": "B",
        "relation_types": ["reports", "updates"],
        "relevance": 0.9,
        "content_sha256": None,
    }
    client, _ = _client([row])
    try:
        response = client.get(f"/api/v1/news/events/{event_id}/coverage?limit=2")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["publication_count"] == 1
    assert payload["items_truncated"] is False
    assert payload["coverage_truncated"] is False
    assert payload["analysis_scope"] == "complete_event"
    assert payload["analysis_is_complete"] is True
    assert payload["page_offset"] == 0
    assert payload["previous_offset"] is None
    assert payload["next_offset"] is None
    assert set(payload["items"][0]["relation_types"]) == {"reports", "updates"}



def test_event_source_coverage_later_page_is_not_marked_complete():
    event_id = uuid4()
    row = {
        "event_id": event_id,
        "event_title": "Reported incident",
        "document_version_id": uuid4(),
        "article_title": "Later report",
        "published_at": datetime(2026, 12, 30, tzinfo=UTC),
        "captured_at": datetime(2026, 12, 30, 1, tzinfo=UTC),
        "source_url": "https://later.example/report",
        "source_id": uuid4(),
        "source_name": "Later outlet",
        "publisher_id": uuid4(),
        "publisher_name": "Later publisher",
        "country_code": "UA",
        "reliability_grade": "B",
        "relation_types": ["reports"],
        "relevance": 0.8,
        "content_sha256": None,
    }
    client, connection = _client([row])
    try:
        response = client.get(
            f"/api/v1/news/events/{event_id}/coverage?limit=2&offset=2"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["page_offset"] == 2
    assert payload["previous_offset"] == 0
    assert payload["next_offset"] is None
    assert payload["coverage_truncated"] is True
    assert payload["analysis_scope"] == "returned_subset"
    assert payload["analysis_is_complete"] is False
    assert any(parameters.get("offset") == 2 for parameters in connection.parameter_history)


def test_event_source_coverage_rejects_offset_above_bound():
    client, _ = _client([])
    try:
        response = client.get(
            f"/api/v1/news/events/{uuid4()}/coverage?offset=10001"
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 422
