import math
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection

BGE_M3_MODEL_KEY = "BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181"


class PostgresSearchService:
    """Lexical search over provenance-aware document chunks."""

    def search(
        self, connection: Connection, query: str, *, limit: int = 20
    ) -> list[dict[str, object]]:
        normalized_query = query.strip()
        if not normalized_query:
            return []
        bounded_limit = min(max(limit, 1), 50)
        rows = connection.execute(
            text(
                """
                WITH search_query AS (
                    SELECT websearch_to_tsquery('simple', :query) AS tsq
                )
                SELECT
                    dc.id AS document_chunk_id,
                    dv.id AS document_version_id,
                    d.id AS document_id,
                    dv.title,
                    s.name AS source_name,
                    d.canonical_url,
                    dv.published_at,
                    dv.captured_at,
                    dc.chunk_index,
                    dc.content_origin,
                    CASE
                        WHEN dc.content_origin = 'article_body'
                             AND spv.redistribution_policy->>'republish_full_text' = 'true'
                            THEN dc.text_content
                        WHEN dc.content_origin = 'feed_title_summary'
                             AND spv.redistribution_policy->>'republish_summary' = 'true'
                            THEN dc.text_content
                        ELSE NULL
                    END AS excerpt,
                    dc.char_start,
                    dc.char_end,
                    dc.article_fetch_result_id,
                    dv.metadata->>'source_policy_version_id' AS policy_version_id,
                    ts_rank_cd(
                        to_tsvector('simple'::regconfig, dc.text_content),
                        search_query.tsq
                    ) AS rank
                FROM osint.document_chunks AS dc
                JOIN osint.document_versions AS dv
                  ON dv.id = dc.document_version_id
                JOIN osint.documents AS d ON d.id = dv.document_id
                JOIN osint.sources AS s ON s.id = d.source_id
                LEFT JOIN osint.source_policy_versions AS spv
                  ON spv.id::text = dv.metadata->>'source_policy_version_id'
                CROSS JOIN search_query
                WHERE search_query.tsq <> ''::tsquery
                  AND to_tsvector('simple'::regconfig, dc.text_content)
                      @@ search_query.tsq
                  AND d.status = 'active'
                  AND s.status = 'active'
                ORDER BY rank DESC, dv.published_at DESC NULLS LAST, dv.captured_at DESC
                LIMIT :limit
                """
            ),
            {"query": normalized_query, "limit": bounded_limit},
        ).mappings().all()
        return [dict(row) for row in rows]


    def semantic_search(
        self,
        connection: Connection,
        query_vector: Sequence[float],
        *,
        limit: int = 20,
    ) -> list[dict[str, object]]:
        if len(query_vector) != 1024:
            raise ValueError("BGE-M3 query vectors must contain 1024 dimensions")
        values = [float(value) for value in query_vector]
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Query vector contains a non-finite value")
        vector_literal = "[" + ",".join(format(value, ".8g") for value in values) + "]"
        bounded_limit = min(max(limit, 1), 50)
        rows = connection.execute(
            text(
                """
                SELECT
                    dc.id AS document_chunk_id,
                    dv.id AS document_version_id,
                    d.id AS document_id,
                    dv.title,
                    s.name AS source_name,
                    d.canonical_url,
                    dv.published_at,
                    dv.captured_at,
                    dc.chunk_index,
                    dc.content_origin,
                    CASE
                        WHEN dc.content_origin = 'article_body'
                             AND spv.redistribution_policy->>'republish_full_text' = 'true'
                            THEN dc.text_content
                        WHEN dc.content_origin = 'feed_title_summary'
                             AND spv.redistribution_policy->>'republish_summary' = 'true'
                            THEN dc.text_content
                        ELSE NULL
                    END AS excerpt,
                    dc.char_start,
                    dc.char_end,
                    dc.article_fetch_result_id,
                    dv.metadata->>'source_policy_version_id' AS policy_version_id,
                    1 - (
                        de.embedding::vector(1024)
                        <=> CAST(:query_vector AS vector(1024))
                    ) AS rank
                FROM osint.document_embeddings AS de
                JOIN osint.document_chunks AS dc
                  ON dc.id = de.document_chunk_id
                JOIN osint.document_versions AS dv
                  ON dv.id = dc.document_version_id
                JOIN osint.documents AS d ON d.id = dv.document_id
                JOIN osint.sources AS s ON s.id = d.source_id
                LEFT JOIN osint.source_policy_versions AS spv
                  ON spv.id::text = dv.metadata->>'source_policy_version_id'
                WHERE de.model_key =
                    'BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181'
                  AND d.status = 'active'
                  AND s.status = 'active'
                ORDER BY
                    de.embedding::vector(1024)
                    <=> CAST(:query_vector AS vector(1024)),
                    dv.published_at DESC NULLS LAST,
                    dv.captured_at DESC
                LIMIT :limit
                """
            ),
            {"query_vector": vector_literal, "limit": bounded_limit},
        ).mappings().all()
        return [dict(row) for row in rows]

    def hybrid_search(
        self,
        connection: Connection,
        query: str,
        query_vector: Sequence[float],
        *,
        limit: int = 20,
    ) -> list[dict[str, object]]:
        bounded_limit = min(max(limit, 1), 50)
        lexical = self.search(connection, query, limit=bounded_limit * 2)
        semantic = self.semantic_search(
            connection, query_vector, limit=bounded_limit * 2
        )
        fused: dict[object, dict[str, object]] = {}
        for results in (lexical, semantic):
            for rank_position, result in enumerate(results, start=1):
                chunk_id = result["document_chunk_id"]
                current = fused.setdefault(
                    chunk_id, {**result, "hybrid_score": 0.0}
                )
                current["hybrid_score"] = float(current["hybrid_score"]) + (
                    1.0 / (60 + rank_position)
                )
        return sorted(
            fused.values(),
            key=lambda result: (
                float(result["hybrid_score"]),
                float(result["rank"]),
            ),
            reverse=True,
        )[:bounded_limit]
