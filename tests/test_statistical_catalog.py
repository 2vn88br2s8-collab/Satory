from __future__ import annotations

import pytest

from satory.statistical_catalog import (
    list_statistical_providers,
    validate_statistical_catalog,
)


def test_catalog_has_unique_safe_provider_metadata() -> None:
    validate_statistical_catalog()
    providers = list_statistical_providers()
    assert len(providers) >= 18
    assert len({provider.provider_id for provider in providers}) == len(providers)
    assert all(provider.documentation_url.startswith("https://") for provider in providers)


def test_catalog_filters_global_labor_and_candidate_providers() -> None:
    providers = list_statistical_providers(
        region="global",
        domain="labor",
        status="candidate",
    )
    ids = {provider.provider_id for provider in providers}
    assert "ilo_stat" in ids
    assert "world_bank" not in ids
    assert "who_gho" not in ids


def test_catalog_search_matches_publisher_and_domain() -> None:
    assert {
        item.provider_id for item in list_statistical_providers(query="food")
    } == {"faostat"}
    assert {
        item.provider_id for item in list_statistical_providers(query="Statistics Canada")
    } == {"statcan"}


def test_catalog_does_not_mark_candidates_as_enabled() -> None:
    candidates = list_statistical_providers(status="candidate")
    assert candidates
    assert all(item.integration_status == "candidate" for item in candidates)
    assert all(item.provider_id != "iea" for item in candidates)


def test_catalog_rejects_unknown_status() -> None:
    with pytest.raises(ValueError, match="unknown integration status"):
        list_statistical_providers(status="enabled")  # type: ignore[arg-type]


def test_catalog_marks_legacy_who_endpoint_for_review() -> None:
    providers = {item.provider_id: item for item in list_statistical_providers()}
    assert providers["ilo_stat"].endpoint_url == "https://sdmx.ilo.org/rest"
    assert providers["ilo_stat"].integration_status == "candidate"
    assert "canonical observation adapter" in providers["ilo_stat"].notes
    assert providers["faostat"].endpoint_url == "https://faostatservices.fao.org/api/v1"
    assert providers["faostat"].authentication == "bearer_token"
    assert providers["faostat"].integration_status == "candidate"
    assert providers["who_gho"].endpoint_url is None
    assert providers["who_gho"].integration_status == "review_required"
