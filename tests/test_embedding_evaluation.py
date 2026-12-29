import pytest

from satory.ingestion.embedding_evaluation import evaluate_retrieval


def test_evaluate_retrieval_reports_cross_language_metrics():
    documents = [
        {"id": "uk_doc", "language": "uk", "text": "Український текст"},
        {"id": "ru_doc", "language": "ru", "text": "Русский текст"},
    ]
    queries = [
        {
            "id": "ru_query",
            "language": "ru",
            "text": "поиск по-русски",
            "relevant_document_ids": ["uk_doc"],
        },
        {
            "id": "uk_query",
            "language": "uk",
            "text": "пошук українською",
            "relevant_document_ids": ["ru_doc"],
        },
    ]
    document_vectors = [[1.0, 0.0], [0.0, 1.0]]
    query_vectors = [[1.0, 0.0], [0.0, 1.0]]

    report = evaluate_retrieval(
        documents, queries, document_vectors, query_vectors, top_k=2
    )

    assert report["aggregate"] == {
        "query_count": 2.0,
        "recall_at_1": 1.0,
        "recall_at_3": 1.0,
        "mrr_at_k": 1.0,
    }
    assert report["by_language_pair"]["ru->uk"]["mrr_at_k"] == 1.0
    assert report["by_language_pair"]["uk->ru"]["recall_at_1"] == 1.0


def test_evaluate_retrieval_rejects_mismatched_dimensions():
    documents = [{"id": "doc", "language": "en", "text": "text"}]
    queries = [
        {
            "id": "query",
            "language": "en",
            "text": "text",
            "relevant_document_ids": ["doc"],
        }
    ]

    with pytest.raises(ValueError, match="dimensions must match"):
        evaluate_retrieval(documents, queries, [[1.0, 0.0]], [[1.0]])


def test_evaluate_retrieval_rejects_zero_vectors():
    documents = [{"id": "doc", "language": "en", "text": "text"}]
    queries = [
        {
            "id": "query",
            "language": "en",
            "text": "text",
            "relevant_document_ids": ["doc"],
        }
    ]

    with pytest.raises(ValueError, match="zero magnitude"):
        evaluate_retrieval(documents, queries, [[0.0, 0.0]], [[1.0, 0.0]])
