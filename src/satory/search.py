from sqlalchemy import text
from sqlalchemy.engine import Connection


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
