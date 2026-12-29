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

    assert report["aggregate"]["query_count"] == 2.0
    assert report["aggregate"]["recall_at_1"] == 1.0
    assert report["aggregate"]["recall_at_3"] == 1.0
    assert report["aggregate"]["recall_at_k"] == 1.0
    assert report["aggregate"]["mrr_at_k"] == 1.0
    assert report["aggregate"]["ndcg_at_k"] == 1.0
    assert report["by_language_pair"]["ru->uk"]["mrr_at_k"] == 1.0
    assert report["by_language_pair"]["uk->ru"]["recall_at_1"] == 1.0


def test_recall_and_ndcg_account_for_all_relevant_documents():
    documents = [
        {"id": "relevant_first", "language": "en", "text": "a"},
        {"id": "irrelevant", "language": "en", "text": "b"},
        {"id": "relevant_third", "language": "en", "text": "c"},
        {"id": "relevant_fourth", "language": "en", "text": "d"},
    ]
    queries = [
        {
            "id": "multi_relevant",
            "language": "en",
            "text": "query",
            "relevant_document_ids": [
                "relevant_first",
                "relevant_third",
                "relevant_fourth",
            ],
        }
    ]
    vectors = [[1.0, 0.0], [0.9, 0.435889894], [0.8, 0.6], [0.6, 0.8]]
    report = evaluate_retrieval(
        documents, queries, vectors, [[1.0, 0.0]], top_k=3
    )
    metrics = report["queries"][0]
    assert metrics["relevant_ranks"] == [1, 3, 4]
    assert metrics["recall_at_1"] == pytest.approx(1 / 3)
    assert metrics["recall_at_3"] == pytest.approx(2 / 3)
    assert metrics["recall_at_k"] == pytest.approx(2 / 3)
    assert 0 < metrics["ndcg_at_k"] < 1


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


def test_evaluate_retrieval_rejects_unknown_relevant_document():
    documents = [{"id": "doc", "language": "en", "text": "text"}]
    queries = [
        {
            "id": "query",
            "language": "en",
            "text": "text",
            "relevant_document_ids": ["missing"],
        }
    ]
    with pytest.raises(ValueError, match="unknown documents"):
        evaluate_retrieval(documents, queries, [[1.0]], [[1.0]])


def test_evaluate_retrieval_rejects_duplicate_document_ids():
    documents = [
        {"id": "doc", "language": "en", "text": "first"},
        {"id": "doc", "language": "en", "text": "second"},
    ]
    queries = [
        {
            "id": "query",
            "language": "en",
            "text": "text",
            "relevant_document_ids": ["doc"],
        }
    ]
    with pytest.raises(ValueError, match="unique"):
        evaluate_retrieval(documents, queries, [[1.0], [1.0]], [[1.0]])
