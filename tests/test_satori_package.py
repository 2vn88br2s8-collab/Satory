from importlib import import_module


def test_canonical_satori_namespace_exposes_application_modules():
    package = import_module("satori")
    config = import_module("satori.core.config")
    legacy_config = import_module("satory.core.config")

    assert package.__version__ == "0.1.0"
    assert config.Settings.__name__ == legacy_config.Settings.__name__


def test_satori_cli_entrypoint_module_is_importable():
    cli = import_module("satori.ingestion.cli")

    assert callable(cli.main)
