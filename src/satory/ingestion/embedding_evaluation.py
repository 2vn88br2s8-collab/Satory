import math
from collections import defaultdict
from collections.abc import Mapping, Sequence


def evaluate_retrieval(
    documents: Sequence[Mapping[str, str]],
    queries: Sequence[Mapping[str, object]],
    document_vectors: Sequence[Sequence[float]],
    query_vectors: Sequence[Sequence[float]],
    *,
    top_k: int = 5,
) -> dict[str, object]:
    if len(documents) != len(document_vectors):
        raise ValueError("Document/vector count mismatch")
    if len(queries) != len(query_vectors):
        raise ValueError("Query/vector count mismatch")
    if not documents or not queries:
        raise ValueError("Evaluation requires at least one document and one query")
    if top_k < 1:
        raise ValueError("top_k must be positive")

    document_ids = [document["id"] for document in documents]
    if len(set(document_ids)) != len(document_ids):
        raise ValueError("Document ids must be unique")
    document_languages = {document["id"]: document["language"] for document in documents}

    dimension = len(document_vectors[0])
    if dimension == 0 or any(len(vector) != dimension for vector in document_vectors):
        raise ValueError("Document vectors must have one consistent non-zero dimension")
    if any(len(vector) != dimension for vector in query_vectors):
        raise ValueError("Query and document vector dimensions must match")

    normalized_documents = [_normalize(vector) for vector in document_vectors]
    normalized_queries = [_normalize(vector) for vector in query_vectors]
    known_document_ids = set(document_ids)
    per_query: list[dict[str, object]] = []
    language_groups: dict[str, list[dict[str, float]]] = defaultdict(list)

    for query, query_vector in zip(queries, normalized_queries, strict=True):
        relevant = set(query["relevant_document_ids"])
        if not relevant:
            raise ValueError(f"Query {query['id']} has no relevant document ids")
        unknown_ids = relevant - known_document_ids
        if unknown_ids:
            raise ValueError(
                f"Query {query['id']} references unknown documents: {sorted(unknown_ids)}"
            )

        scores = [
            sum(
                query_value * document_value
                for query_value, document_value in zip(
                    query_vector, document_vector, strict=True
                )
            )
            for document_vector in normalized_documents
        ]
        ranked_indices = sorted(
            range(len(scores)), key=lambda index: (-scores[index], document_ids[index])
        )
        ranked_ids = [document_ids[index] for index in ranked_indices]
        relevant_ranks = [
            rank
            for rank, document_id in enumerate(ranked_ids, start=1)
            if document_id in relevant
        ]
        first_rank = relevant_ranks[0] if relevant_ranks else None
        hits_at_k = sum(rank <= top_k for rank in relevant_ranks)
        recall_at_1 = sum(rank <= 1 for rank in relevant_ranks) / len(relevant)
        recall_at_3 = sum(rank <= 3 for rank in relevant_ranks) / len(relevant)
        recall_at_k = hits_at_k / len(relevant)
        reciprocal_rank = (
            1.0 / first_rank if first_rank is not None and first_rank <= top_k else 0.0
        )
        dcg = sum(
            1.0 / math.log2(rank + 1)
            for rank in relevant_ranks
            if rank <= top_k
        )
        ideal_hits = min(len(relevant), top_k)
        ideal_dcg = sum(
            1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1)
        )
        ndcg_at_k = dcg / ideal_dcg if ideal_dcg else 0.0
        relevant_languages = sorted(
            {document_languages[document_id] for document_id in relevant}
        )
        metrics = {
            "reciprocal_rank_at_k": reciprocal_rank,
            "recall_at_1": recall_at_1,
            "recall_at_3": recall_at_3,
            "recall_at_k": recall_at_k,
            "ndcg_at_k": ndcg_at_k,
        }
        per_query.append(
            {
                "query_id": query["id"],
                "query_language": query["language"],
                "relevant_languages": relevant_languages,
                "relevant_count": len(relevant),
                "relevant_ranks": relevant_ranks,
                "first_relevant_rank": first_rank,
                **metrics,
                "top_results": [
                    {
                        "document_id": document_ids[index],
                        "score": round(scores[index], 6),
                    }
                    for index in ranked_indices[:top_k]
                ],
            }
        )
        for language in relevant_languages:
            language_groups[f"{query['language']}->{language}"].append(metrics)

    return {
        "dimension": dimension,
        "top_k": top_k,
        "aggregate": _aggregate(per_query),
        "by_language_pair": {
            language_pair: _aggregate(metrics)
            for language_pair, metrics in sorted(language_groups.items())
        },
        "queries": per_query,
    }


def _normalize(vector: Sequence[float]) -> list[float]:
    values = [float(value) for value in vector]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Embedding vector contains a non-finite value")
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0:
        raise ValueError("Embedding vector has zero magnitude")
    return [value / norm for value in values]


def _aggregate(rows: Sequence[Mapping[str, object]]) -> dict[str, float]:
    metric_names = (
        "recall_at_1",
        "recall_at_3",
        "recall_at_k",
        "reciprocal_rank_at_k",
        "ndcg_at_k",
    )
    if not rows:
        return {"query_count": 0.0, **{name: 0.0 for name in metric_names}}
    count = len(rows)
    return {
        "query_count": float(count),
        **{
            name: sum(float(row[name]) for row in rows) / count
            for name in metric_names
        },
        "mrr_at_k": sum(
            float(row["reciprocal_rank_at_k"]) for row in rows
        ) / count,
    }
