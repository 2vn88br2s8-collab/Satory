import math
from collections.abc import Sequence
from uuid import UUID

import httpx
from sqlalchemy import Engine, text


class HttpEmbeddingProvider:
    """Call a self-hosted Text Embeddings Inference /embed endpoint."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        endpoint: str,
        *,
        model_key: str,
        dimension: int = 1024,
        api_key: str | None = None,
    ) -> None:
        self._client = client
        self._endpoint = endpoint.rstrip("/") + "/embed"
        self._model_key = model_key
        self._dimension = dimension
        self._api_key = api_key

    @property
    def model_key(self) -> str:
        return self._model_key

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        headers = (
            {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        )
        response = await self._client.post(
            self._endpoint,
            json={"inputs": list(texts)},
            headers=headers,
            timeout=httpx.Timeout(120.0, connect=5.0),
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, list) or len(payload) != len(texts):
            raise ValueError("Embedding provider returned an unexpected batch shape")

        vectors: list[list[float]] = []
        for vector in payload:
            if not isinstance(vector, list) or len(vector) != self._dimension:
                raise ValueError(
                    f"Embedding provider must return {self._dimension}-dimensional vectors"
                )
            values = [float(value) for value in vector]
            if not all(math.isfinite(value) for value in values):
                raise ValueError("Embedding provider returned a non-finite vector value")
            vectors.append(values)
        return vectors


class EmbeddingService:
    """Create idempotent BGE-M3 embeddings for individual document chunks."""

    def __init__(self, engine: Engine, provider: HttpEmbeddingProvider) -> None:
        self._engine = engine
        self._provider = provider

    def enqueue_missing(self, *, limit: int = 100) -> int:
        bounded_limit = min(max(limit, 1), 1000)
        with self._engine.begin() as connection:
            rows = connection.execute(
                text(
                    """
                    INSERT INTO osint.processing_jobs (
                        job_type, object_type, object_id, priority, idempotency_key
                    )
                    SELECT
                        'embed_chunk',
                        'document_chunk',
                        dc.id,
                        -1,
                        'embed:' || dc.id::text || ':' || :model_key
                    FROM osint.document_chunks AS dc
                    LEFT JOIN osint.document_embeddings AS de
                      ON de.document_chunk_id = dc.id
                     AND de.model_key = :model_key
                    WHERE de.id IS NULL
                    ORDER BY dc.id
                    LIMIT :limit
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING id
                    """
                ),
                {"model_key": self._provider.model_key, "limit": bounded_limit},
            ).scalars().all()
        return len(rows)

    async def process_chunks(self, chunk_ids: Sequence[UUID]) -> int:
        unique_ids = list(dict.fromkeys(chunk_ids))
        if not unique_ids:
            return 0
        with self._engine.connect() as connection:
            chunks = connection.execute(
                text(
                    """
                    SELECT dc.id, dc.text_content
                    FROM osint.document_chunks AS dc
                    WHERE dc.id = ANY(CAST(:chunk_ids AS uuid[]))
                      AND NOT EXISTS (
                          SELECT 1
                          FROM osint.document_embeddings AS de
                          WHERE de.document_chunk_id = dc.id
                            AND de.model_key = :model_key
                      )
                    ORDER BY dc.id
                    """
                ),
                {"chunk_ids": unique_ids, "model_key": self._provider.model_key},
            ).mappings().all()
        if not chunks:
            return 0

        vectors = await self._provider.embed([chunk["text_content"] for chunk in chunks])
        if len(vectors) != len(chunks):
            raise ValueError("Embedding provider returned an invalid batch length")
        serialized = [
            _serialize_vector(vector, expected_dimension=self._provider.dimension)
            for vector in vectors
        ]

        inserted = 0
        with self._engine.begin() as connection:
            for chunk, vector_literal in zip(chunks, serialized, strict=True):
                result = connection.execute(
                    text(
                        """
                        INSERT INTO osint.document_embeddings (
                            document_chunk_id, model_key, embedding
                        )
                        VALUES (
                            :chunk_id, :model_key, CAST(:embedding AS vector)
                        )
                        ON CONFLICT (document_chunk_id, model_key) DO NOTHING
                        """
                    ),
                    {
                        "chunk_id": chunk["id"],
                        "model_key": self._provider.model_key,
                        "embedding": vector_literal,
                    },
                )
                inserted += result.rowcount == 1
        return inserted

    async def process_chunk(self, chunk_id: UUID) -> bool:
        with self._engine.connect() as connection:
            chunk = connection.execute(
                text(
                    """
                    SELECT dc.id, dc.text_content
                    FROM osint.document_chunks AS dc
                    WHERE dc.id = :chunk_id
                    """
                ),
                {"chunk_id": chunk_id},
            ).mappings().first()
            if chunk is None:
                return False
            existing = connection.execute(
                text(
                    """
                    SELECT 1
                    FROM osint.document_embeddings
                    WHERE document_chunk_id = :chunk_id
                      AND model_key = :model_key
                    """
                ),
                {"chunk_id": chunk_id, "model_key": self._provider.model_key},
            ).first()
            if existing:
                return False

        vectors = await self._provider.embed([chunk["text_content"]])
        if len(vectors) != 1 or len(vectors[0]) != self._provider.dimension:
            raise ValueError("Embedding provider returned an invalid vector shape")
        vector_literal = _serialize_vector(vectors[0])

        with self._engine.begin() as connection:
            result = connection.execute(
                text(
                    """
                    INSERT INTO osint.document_embeddings (
                        document_chunk_id, model_key, embedding
                    )
                    VALUES (
                        :chunk_id, :model_key, CAST(:embedding AS vector)
                    )
                    ON CONFLICT (document_chunk_id, model_key) DO NOTHING
                    """
                ),
                {
                    "chunk_id": chunk_id,
                    "model_key": self._provider.model_key,
                    "embedding": vector_literal,
                },
            )
        return result.rowcount == 1



def _serialize_vector(
    vector: Sequence[float], *, expected_dimension: int = 1024
) -> str:
    if len(vector) != expected_dimension:
        raise ValueError(
            f"Embedding provider must return {expected_dimension}-dimensional vectors"
        )
    values = [float(value) for value in vector]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Embedding provider returned a non-finite vector value")
    return "[" + ",".join(format(value, ".8g") for value in values) + "]"
