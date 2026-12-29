import argparse
import asyncio
import json
from pathlib import Path

import httpx

from satory.core.config import get_settings
from satory.ingestion.embedding_evaluation import evaluate_retrieval
from satory.ingestion.embeddings import HttpEmbeddingProvider
from satory.search import BGE_M3_MODEL_KEY


async def run_evaluation(fixture_path: Path, *, top_k: int) -> dict[str, object]:
    settings = get_settings()
    if not settings.embedding_endpoint:
        raise RuntimeError("Set SATORY_EMBEDDING_ENDPOINT to a controlled TEI base URL")
    if (
        settings.embedding_model_key != BGE_M3_MODEL_KEY
        or settings.embedding_dimension != 1024
    ):
        raise RuntimeError("Evaluation requires the pinned 1024-dimensional BGE-M3 model")

    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    documents = fixture["documents"]
    queries = fixture["queries"]
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=5.0)
    ) as client:
        provider = HttpEmbeddingProvider(
            client,
            settings.embedding_endpoint,
            model_key=settings.embedding_model_key,
            dimension=settings.embedding_dimension,
            api_key=settings.embedding_api_key,
        )
        document_vectors = await provider.embed(
            [document["text"] for document in documents]
        )
        query_vectors = await provider.embed([query["text"] for query in queries])

    report = evaluate_retrieval(
        documents,
        queries,
        document_vectors,
        query_vectors,
        top_k=top_k,
    )
    return {
        "model_key": settings.embedding_model_key,
        "fixture": str(fixture_path),
        "description": fixture.get("description"),
        **report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Evaluate pinned multilingual BGE-M3 retrieval on a synthetic corpus."
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path("tests/fixtures/multilingual_embedding_eval.json"),
    )
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    report = asyncio.run(run_evaluation(args.fixture, top_k=args.top_k))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
