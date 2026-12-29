from unittest.mock import MagicMock
from uuid import uuid4

from satory.ingestion.jobs import ProcessingJobQueue


def test_claim_many_returns_locked_jobs_and_bounds_batch_size():
    engine = MagicMock()
    connection = MagicMock()
    rows = [
        {
            "id": uuid4(),
            "job_type": "embed_chunk",
            "object_type": "document_chunk",
            "object_id": uuid4(),
            "attempts": 1,
            "max_attempts": 5,
            "locked_by": "worker-a",
        },
        {
            "id": uuid4(),
            "job_type": "embed_chunk",
            "object_type": "document_chunk",
            "object_id": uuid4(),
            "attempts": 2,
            "max_attempts": 5,
            "locked_by": "worker-a",
        },
    ]
    result = MagicMock()
    result.mappings.return_value.all.return_value = rows
    connection.execute.return_value = result
    transaction = MagicMock()
    transaction.__enter__.return_value = connection
    engine.begin.return_value = transaction

    jobs = ProcessingJobQueue(engine).claim_many(
        "worker-a", job_types=("embed_chunk",), limit=5000
    )

    assert len(jobs) == 2
    assert [job.job_type for job in jobs] == ["embed_chunk", "embed_chunk"]
    params = connection.execute.call_args.args[1]
    assert params == {
        "worker_id": "worker-a",
        "job_types": ["embed_chunk"],
        "limit": 1000,
    }
    assert "FOR UPDATE SKIP LOCKED" in str(connection.execute.call_args.args[0])


def test_claim_many_with_no_job_types_does_not_open_transaction():
    engine = MagicMock()

    assert ProcessingJobQueue(engine).claim_many("worker-a", job_types=[]) == []
    engine.begin.assert_not_called()
