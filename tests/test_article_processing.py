from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from satory.ingestion.article_fetcher import ExtractedArticle
from satory.ingestion.article_processing import ArticleFetchService, _split_article_text
from satory.ingestion.repository import ArticleFetchContext


class FakeObjectStore:
    def __init__(self):
        self.objects = []

    def put(self, key, payload):
        self.objects.append((key, payload))
        return f"file:///objects/{key}"

    def delete(self, key):
        self.objects = [
            (stored_key, payload)
            for stored_key, payload in self.objects
            if stored_key != key
        ]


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
    policy_check.scalar_one.return_value = True
    result_insert = MagicMock()
    article_result_id = uuid4()
    result_insert.scalar_one_or_none.return_value = article_result_id
    first_chunk_index = MagicMock()
    first_chunk_index.scalar_one.return_value = 4
    chunk_insert = MagicMock()
    connection.execute.side_effect = [
        MagicMock(),
        duplicate_check,
        policy_check,
        raw_object_insert,
        result_insert,
        first_chunk_index,
        chunk_insert,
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
    assert connection.execute.call_count == 7
    raw_params = connection.execute.call_args_list[3].args[1]
    result_params = connection.execute.call_args_list[4].args[1]
    chunk_params = connection.execute.call_args_list[6].args[1]
    assert raw_params["sha256"] == result_params["content_sha256"]
    assert result_params["policy_version_id"] == context.policy_version_id
    assert result_params["extracted_text"] == "Extracted article body."
    assert chunk_params["document_version_id"] == context.document_version_id
    assert chunk_params["chunk_index"] == 4
    assert chunk_params["article_fetch_result_id"] == article_result_id
    assert store.objects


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
    assert connection.execute.call_count == 2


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


def test_article_text_chunks_preserve_offsets_and_overlap():
    source = "one two three four five six seven eight"
    chunks = list(_split_article_text(source, max_chunk_chars=18, overlap_chars=5))

    assert chunks
    for chunk_text, start, end in chunks:
        assert source[start:end] == chunk_text
    assert chunks[0][1] == 0
    assert chunks[-1][2] == len(source)


@pytest.mark.asyncio
async def test_failed_database_persistence_deletes_uploaded_article_object():
    context = make_context()
    repository = MagicMock()
    repository.get_article_fetch_context.side_effect = [context, context]
    connection = MagicMock()
    duplicate_check = MagicMock()
    duplicate_check.first.return_value = None
    policy_check = MagicMock()
    policy_check.scalar_one.return_value = True
    connection.execute.side_effect = [
        MagicMock(),
        duplicate_check,
        policy_check,
        RuntimeError("database insert failed"),
    ]
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    repository._engine.begin.return_value = transaction

    store = FakeObjectStore()
    service = ArticleFetchService(repository, store, FakeFetcher(make_article()))

    with pytest.raises(RuntimeError, match="database insert failed"):
        await service.process_version(context.document_version_id)

    assert len(store.objects) == 0



@pytest.mark.asyncio
async def test_final_redirect_host_is_revalidated_before_storage():
    context = make_context()
    article = replace(
        make_article(),
        canonical_url="https://unapproved.example.net/story",
    )
    repository = MagicMock()
    repository.get_article_fetch_context.side_effect = [context, context]
    store = FakeObjectStore()
    service = ArticleFetchService(repository, store, FakeFetcher(article))

    with pytest.raises(PermissionError, match="approved host list"):
        await service.process_version(context.document_version_id)

    assert store.objects == []
    repository._engine.begin.assert_not_called()


@pytest.mark.asyncio
async def test_policy_revoked_before_storage_does_not_upload_object():
    context = make_context()
    repository = MagicMock()
    repository.get_article_fetch_context.side_effect = [context, context]
    connection = MagicMock()
    duplicate_check = MagicMock()
    duplicate_check.first.return_value = None
    policy_check = MagicMock()
    policy_check.scalar_one.return_value = False
    connection.execute.side_effect = [MagicMock(), duplicate_check, policy_check]
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    repository._engine.begin.return_value = transaction

    store = FakeObjectStore()
    service = ArticleFetchService(repository, store, FakeFetcher(make_article()))

    with pytest.raises(PermissionError, match="withdrawn before persistence"):
        await service.process_version(context.document_version_id)

    assert store.objects == []
