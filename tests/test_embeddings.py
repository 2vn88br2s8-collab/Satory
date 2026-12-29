from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest

from satory.ingestion.embeddings import EmbeddingService, HttpEmbeddingProvider

MODEL_KEY = "BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181"


@pytest.mark.asyncio
async def test_http_embedding_provider_posts_to_tei_and_validates_dimensions():
    seen = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        seen["payload"] = request.read().decode("utf-8")
        return httpx.Response(200, json=[[0.25] * 1024], request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = HttpEmbeddingProvider(
            client,
            "https://embeddings.internal",
            model_key=MODEL_KEY,
            api_key="test-token",
        )
        vectors = await provider.embed(["A test article chunk"])

    assert seen["url"] == "https://embeddings.internal/embed"
    assert seen["authorization"] == "Bearer test-token"
    assert '"inputs":["A test article chunk"]' in seen["payload"]
    assert len(vectors) == 1
    assert len(vectors[0]) == 1024


@pytest.mark.asyncio
async def test_http_embedding_provider_rejects_wrong_dimension():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[[0.1, 0.2]], request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = HttpEmbeddingProvider(
            client,
            "https://embeddings.internal",
            model_key=MODEL_KEY,
        )
        with pytest.raises(ValueError, match="1024-dimensional"):
            await provider.embed(["too short"])


@pytest.mark.asyncio
async def test_embedding_service_persists_vector_idempotently():
    chunk_id = uuid4()
    engine = MagicMock()
    read_connection = MagicMock()
    chunk_result = MagicMock()
    chunk_result.mappings.return_value.first.return_value = {
        "id": chunk_id,
        "text_content": "A test article chunk",
    }
    existing_result = MagicMock()
    existing_result.first.return_value = None
    read_connection.execute.side_effect = [chunk_result, existing_result]
    read_context = MagicMock()
    read_context.__enter__.return_value = read_connection
    engine.connect.return_value = read_context

    write_connection = MagicMock()
    insert_result = MagicMock()
    insert_result.rowcount = 1
    write_connection.execute.return_value = insert_result
    write_context = MagicMock()
    write_context.__enter__.return_value = write_connection
    engine.begin.return_value = write_context

    provider = MagicMock()
    provider.model_key = MODEL_KEY
    provider.dimension = 1024
    provider.embed = MagicMock()
    provider.embed.return_value = [[0.125] * 1024]

    async def embed(texts):
        return [[0.125] * 1024]

    provider.embed.side_effect = embed
    service = EmbeddingService(engine, provider)

    assert await service.process_chunk(chunk_id) is True

    insert_params = write_connection.execute.call_args.args[1]
    assert insert_params["chunk_id"] == chunk_id
    assert insert_params["model_key"] == MODEL_KEY
    assert insert_params["embedding"].startswith("[0.125,0.125")


def test_embedding_service_enqueues_only_missing_chunks():
    engine = MagicMock()
    connection = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [uuid4(), uuid4(), uuid4()]
    connection.execute.return_value = result
    context = MagicMock()
    context.__enter__.return_value = connection
    engine.begin.return_value = context

    service = EmbeddingService(engine, MagicMock(model_key=MODEL_KEY))

    assert service.enqueue_missing(limit=5000) == 3
    params = connection.execute.call_args.args[1]
    assert params == {"model_key": MODEL_KEY, "limit": 1000}
    assert "ON CONFLICT (idempotency_key) DO NOTHING" in str(
        connection.execute.call_args.args[0]
    )


@pytest.mark.asyncio
async def test_embedding_service_skips_existing_embedding():
    chunk_id = uuid4()
    engine = MagicMock()
    connection = MagicMock()
    chunk_result = MagicMock()
    chunk_result.mappings.return_value.first.return_value = {
        "id": chunk_id,
        "text_content": "Already embedded",
    }
    existing_result = MagicMock()
    existing_result.first.return_value = (1,)
    connection.execute.side_effect = [chunk_result, existing_result]
    context = MagicMock()
    context.__enter__.return_value = connection
    engine.connect.return_value = context

    provider = MagicMock()
    provider.model_key = MODEL_KEY
    provider.dimension = 1024
    service = EmbeddingService(engine, provider)

    assert await service.process_chunk(chunk_id) is False
    provider.embed.assert_not_called()
    engine.begin.assert_not_called()



@pytest.mark.asyncio
async def test_embedding_service_batches_multiple_chunks_in_one_provider_call():
    chunk_ids = [uuid4(), uuid4()]
    engine = MagicMock()
    read_connection = MagicMock()
    chunk_result = MagicMock()
    chunk_result.mappings.return_value.all.return_value = [
        {"id": chunk_ids[0], "text_content": "first chunk"},
        {"id": chunk_ids[1], "text_content": "second chunk"},
    ]
    read_connection.execute.return_value = chunk_result
    read_context = MagicMock()
    read_context.__enter__.return_value = read_connection
    engine.connect.return_value = read_context

    write_connection = MagicMock()
    insert_result = MagicMock()
    insert_result.rowcount = 1
    write_connection.execute.return_value = insert_result
    write_context = MagicMock()
    write_context.__enter__.return_value = write_connection
    engine.begin.return_value = write_context

    class BatchProvider:
        model_key = MODEL_KEY
        dimension = 1024

        def __init__(self):
            self.seen_texts = None

        async def embed(self, texts):
            self.seen_texts = list(texts)
            return [[0.5] * 1024 for _ in texts]

    provider = BatchProvider()
    service = EmbeddingService(engine, provider)

    inserted = await service.process_chunks(chunk_ids)

    assert inserted == 2
    assert provider.seen_texts == ["first chunk", "second chunk"]
    assert write_connection.execute.call_count == 2
