from importlib import import_module


def test_canonical_satori_namespace_exposes_application_modules():
    package = import_module("satori")
    config = import_module("satori.core.config")
    legacy_config = import_module("satory.core.config")

    assert package.__version__ == "0.1.0"
    assert package.__file__.endswith("/satori/__init__.py")
    assert config.Settings(_env_file=None).redis_url is None
    assert legacy_config.Settings(_env_file=None).redis_url is None


def test_all_satori_cli_entrypoint_modules_are_importable():
    for module_name in (
        "satori.ingestion.cli",
        "satori.ingestion.worker",
        "satori.ingestion.registry_cli",
    ):
        module = import_module(module_name)
        assert callable(module.main)
