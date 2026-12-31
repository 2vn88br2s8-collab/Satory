"""Regression coverage for the historical package compatibility namespace."""
from importlib import import_module


def test_legacy_namespace_reuses_canonical_module_objects():
    for suffix in (
        ".ingestion.models",
        ".shade_controller",
        ".auth",
    ):
        canonical = import_module("satori" + suffix)
        legacy = import_module("satory" + suffix)
        assert legacy is canonical


def test_legacy_namespace_preserves_exception_identity():
    canonical = import_module("satori.ingestion.models")
    legacy = import_module("satory.ingestion.models")
    assert legacy.SourceFetchError is canonical.SourceFetchError
