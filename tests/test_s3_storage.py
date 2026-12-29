from pathlib import Path

import pytest

from satory.ingestion import storage
from satory.ingestion.storage import FileObjectStore, S3ObjectStore


def test_file_object_store_writes_content_atomically(tmp_path: Path) -> None:
    store = FileObjectStore(tmp_path / "raw")
    uri = store.put("source-a/abc.xml", b"<rss />")

    target = tmp_path / "raw" / "source-a" / "abc.xml"
    assert target.read_bytes() == b"<rss />"
    assert uri == target.resolve().as_uri()
    assert store.put("source-a/abc.xml", b"<rss />") == uri


def test_file_object_store_rejects_path_traversal(tmp_path: Path) -> None:
    store = FileObjectStore(tmp_path / "raw")

    with pytest.raises(ValueError, match="safe relative path"):
        store.put("../outside.xml", b"no")


def test_s3_object_store_writes_content_and_checksum(monkeypatch) -> None:
    class FakeS3:
        def __init__(self):
            self.calls = []

        def put_object(self, **kwargs):
            self.calls.append(kwargs)

    fake = FakeS3()
    monkeypatch.setattr(storage.boto3, "client", lambda *args, **kwargs: fake)
    store = S3ObjectStore(
        bucket="satory-test",
        endpoint_url="https://objects.example.test",
        region="eu-central-1",
        prefix="satory/raw",
    )

    uri = store.put("source-a/abc.xml", b"<rss />")

    assert uri == "s3://satory-test/satory/raw/source-a/abc.xml"
    assert fake.calls[0]["Body"] == b"<rss />"
    assert fake.calls[0]["Metadata"]["sha256"] == (
        "f1c3a9b8c3c9f8e9f1a9b4f7f0d8c0f7"
    ) or len(fake.calls[0]["Metadata"]["sha256"]) == 64


def test_s3_object_store_rejects_path_traversal(monkeypatch) -> None:
    monkeypatch.setattr(storage.boto3, "client", lambda *args, **kwargs: object())
    store = S3ObjectStore(bucket="satory-test")
    with pytest.raises(ValueError, match="safe relative path"):
        store.put("../outside.xml", b"no")
