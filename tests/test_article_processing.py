from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import MagicMock

import pytest

from satory.ingestion.article_fetcher import ExtractedArticle
from satory.ingestion.article_processing import ArticleFetchService
from satory.ingestion.repository import ArticleFetchContext


class FakeObjectStore:
    def __init__(self):
        self.objects = []

    def put(self, key, payload):
        self.objects.append((key, payload))
        return f"file:///objects/{key}"


class FakeFetcher:
    def __init__(self, article):
        self.article = article
        self.urls = []

    async def fetch(self, url, policy):
        self.urls.append((url, policy))
        return self.article


def make_context(policy_id=None):
    return ArticleFetchContext(
        document_version_id=uuid4(),
        source_id=uuid4(),
        canonical_url="https://news.example.org/story",
        policy_version_id=policy_id or uuid4(),
        allowed_content_hosts=("news.example.org",),
        robots_policy="allow",
        max_retention_days=30,
    )


def make_article():
    return ExtractedArticle(
        canonical_url="https://news.example.org/story",
        text="Extracted article body.",
        content_type="text/html",
        sha256="unused-by-service",
        fetched_at=datetime.now(UTC).isoformat(),
        raw_html=b"<html><body>article</body></html>",
    )


@pytest.mark.asyncio
async def test_article_fetch_persists_raw_object_and_policy_provenance():
    context = make_context()
    repository = MagicMock()
    repository.get_article_fetch_context.side_effect = [context, context]

    connection = MagicMock()
    duplicate_check = MagicMock()
    duplicate_check.first.return_value = None
    raw_object_insert = MagicMock()
    raw_object_insert.scalar_one.return_value = uuid4()
    policy_check = MagicMock()
    policy_check.first.return_value = (1,)
    result_insert = MagicMock()
    connection.execute.side_effect = [
        duplicate_check,
        raw_object_insert,
        policy_check,
        result_insert,
    ]
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    repository._engine.begin.return_value = transaction

    store = FakeObjectStore()
    fetcher = FakeFetcher(make_article())
    service = ArticleFetchService(repository, store, fetcher)

    saved = await service.process_version(context.document_version_id)

    assert saved is True
    assert len(store.objects) == 1
    assert store.objects[0][1] == fetcher.article.raw_html
    assert connection.execute.call_count == 4
    raw_params = connection.execute.call_args_list[1].args[1]
    result_params = connection.execute.call_args_list[3].args[1]
    assert raw_params["sha256"] == result_params["content_sha256"]
    assert result_params["policy_version_id"] == context.policy_version_id
    assert result_params["extracted_text"] == "Extracted article body."


@pytest.mark.asyncio
async def test_duplicate_article_content_is_not_written_twice():
    context = make_context()
    repository = MagicMock()
    repository.get_article_fetch_context.return_value = context
    connection = MagicMock()
    duplicate_check = MagicMock()
    duplicate_check.first.return_value = (1,)
    connection.execute.return_value = duplicate_check
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    repository._engine.begin.return_value = transaction

    store = FakeObjectStore()
    service = ArticleFetchService(repository, store, FakeFetcher(make_article()))

    saved = await service.process_version(context.document_version_id)

    assert saved is False
    assert store.objects == []
    assert connection.execute.call_count == 1


@pytest.mark.asyncio
async def test_policy_change_during_fetch_prevents_persistence():
    initial = make_context()
    changed = make_context()
    repository = MagicMock()
    repository.get_article_fetch_context.side_effect = [initial, changed]
    store = FakeObjectStore()
    service = ArticleFetchService(repository, store, FakeFetcher(make_article()))

    with pytest.raises(PermissionError, match="policy changed"):
        await service.process_version(initial.document_version_id)

    assert store.objects == []
    repository._engine.begin.assert_not_called()
