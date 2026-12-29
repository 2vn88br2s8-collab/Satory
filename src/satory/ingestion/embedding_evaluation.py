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

    dimension = len(document_vectors[0])
    if dimension == 0 or any(len(vector) != dimension for vector in document_vectors):
        raise ValueError("Document vectors must have one consistent non-zero dimension")
    if any(len(vector) != dimension for vector in query_vectors):
        raise ValueError("Query and document vector dimensions must match")

    normalized_documents = [_normalize(vector) for vector in document_vectors]
    normalized_queries = [_normalize(vector) for vector in query_vectors]
    document_ids = [document["id"] for document in documents]
    document_languages = {document["id"]: document["language"] for document in documents}

    per_query: list[dict[str, object]] = []
    language_groups: dict[str, list[dict[str, float]]] = defaultdict(list)
    for query, query_vector in zip(queries, normalized_queries, strict=True):
        scores = [
            sum(query_value * document_value for query_value, document_value in zip(
                query_vector, document_vector, strict=True
            ))
            for document_vector in normalized_documents
        ]
        ranked_indices = sorted(
            range(len(scores)), key=lambda index: scores[index], reverse=True
        )
        relevant = set(query["relevant_document_ids"])
        relevant_ranks = [
            rank
            for rank, index in enumerate(ranked_indices, start=1)
            if document_ids[index] in relevant
        ]
        first_rank = min(relevant_ranks, default=None)
        reciprocal_rank = (
            1.0 / first_rank if first_rank is not None and first_rank <= top_k else 0.0
        )
        result = {
            "query_id": query["id"],
            "query_language": query["language"],
            "relevant_languages": sorted(
                {document_languages[document_id] for document_id in relevant}
            ),
            "first_relevant_rank": first_rank,
            "reciprocal_rank_at_k": reciprocal_rank,
            "recall_at_1": float(first_rank == 1),
            "recall_at_3": float(first_rank is not None and first_rank <= 3),
            "top_results": [
                {
                    "document_id": document_ids[index],
                    "score": round(scores[index], 6),
                }
                for index in ranked_indices[:top_k]
            ],
        }
        per_query.append(result)
        for language in result["relevant_languages"]:
            language_groups[f"{query['language']}->{language}"].append(
                {
                    "reciprocal_rank_at_k": reciprocal_rank,
                    "recall_at_1": result["recall_at_1"],
                    "recall_at_3": result["recall_at_3"],
                }
            )

    aggregate = _aggregate(per_query)
    by_language_pair = {
        language_pair: _aggregate(metrics)
        for language_pair, metrics in sorted(language_groups.items())
    }
    return {
        "dimension": dimension,
        "top_k": top_k,
        "aggregate": aggregate,
        "by_language_pair": by_language_pair,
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
    if not rows:
        return {
            "query_count": 0.0,
            "recall_at_1": 0.0,
            "recall_at_3": 0.0,
            "mrr_at_k": 0.0,
        }
    count = len(rows)
    return {
        "query_count": float(count),
        "recall_at_1": sum(float(row["recall_at_1"]) for row in rows) / count,
        "recall_at_3": sum(float(row["recall_at_3"]) for row in rows) / count,
        "mrr_at_k": sum(float(row["reciprocal_rank_at_k"]) for row in rows) / count,
    }
