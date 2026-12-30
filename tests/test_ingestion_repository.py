from __future__ import annotations

from contextlib import contextmanager
from uuid import UUID

from satory.ingestion.repository import PostgresIngestionRepository


class _Result:
    def __init__(self, row):
        self._row = row

    def mappings(self):
        return self

    def first(self):
        return self._row


class _Connection:
    def __init__(self, row):
        self.row = row
        self.statement = ""

    def execute(self, statement, params):
        self.statement = str(statement)
        assert params["endpoint_id"] == self.row["id"]
        return _Result(self.row)


class _Engine:
    def __init__(self, row):
        self.connection = _Connection(row)

    @contextmanager
    def connect(self):
        yield self.connection


def test_enabled_endpoint_accepts_ilostat_after_reviewed_policy_join():
    endpoint_id = UUID("00000000-0000-4000-8000-000000000241")
    source_id = UUID("00000000-0000-4000-8000-000000000242")
    row = {
        "id": endpoint_id,
        "source_id": source_id,
        "endpoint_url": "https://sdmx.ilo.org/rest",
        "access_method": "rest",
        "format": "ilostat_sdmx_csv",
        "config": {
            "flow_ref": "DF_LFS",
            "series_key": "A.US.SEX_T.AGE_YTHADULT.FREQ_A",
        },
        "policy_version_id": UUID("00000000-0000-4000-8000-000000000243"),
        "robots_policy": "not_applicable",
        "allow_full_text_storage": False,
        "allowed_content_hosts": [],
        "max_retention_days": 365,
    }
    engine = _Engine(row)

    endpoint = PostgresIngestionRepository(engine).get_enabled_endpoint(endpoint_id)

    assert endpoint.format == "ilostat_sdmx_csv"
    assert endpoint.access_method == "rest"
    assert endpoint.policy_version_id == row["policy_version_id"]
    assert "ilostat_sdmx_csv" in engine.connection.statement
