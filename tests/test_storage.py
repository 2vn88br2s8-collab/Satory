from pathlib import Path

import pytest

from satory.ingestion.storage import FileObjectStore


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



def test_file_object_store_deletes_only_the_requested_object(tmp_path: Path) -> None:
    store = FileObjectStore(tmp_path / "raw")
    first_uri = store.put("source-a/first.html", b"first")
    second_uri = store.put("source-a/second.html", b"second")

    store.delete("source-a/first.html")

    assert not Path(first_uri.removeprefix("file://")).exists()
    assert Path(second_uri.removeprefix("file://")).read_bytes() == b"second"
