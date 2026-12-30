"""Curated inventory of official statistical providers and integration readiness.

This catalogue is discovery metadata, not a source-approval bypass. Candidate providers
must pass the normal terms, retention, robots, security and endpoint review before use.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

IntegrationStatus = Literal["implemented", "candidate", "review_required"]


@dataclass(frozen=True, slots=True)
class StatisticalProvider:
    provider_id: str
    name: str
    publisher: str
    regions: tuple[str, ...]
    domains: tuple[str, ...]
    access_method: str
    data_format: str
    endpoint_url: str | None
    documentation_url: str
    authentication: str
    integration_status: IntegrationStatus
    notes: str


_PROVIDERS = (
    StatisticalProvider(
        "world_bank", "World Development Indicators", "World Bank",
        ("global",), ("economy", "poverty", "population", "trade", "energy", "health"),
        "REST", "JSON", "https://api.worldbank.org/v2",
        "https://datahelpdesk.worldbank.org/knowledgebase/articles/889392",
        "none",
        "implemented",
        "World Bank API v2 client is implemented; endpoint policy still gates ingestion.",
    ),
    StatisticalProvider(
        "eurostat", "Eurostat", "European Commission",
        ("EU", "EEA", "Europe"),
        ("economy", "population", "labor", "trade", "energy", "environment"),
        "REST", "JSON-stat", "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data",
        "https://ec.europa.eu/eurostat/web/user-guides/data-browser/"
        "api-data-access/api-getting-started",
        "none", "implemented", "Dataset-specific paths and query dimensions are required.",
    ),
    StatisticalProvider(
        "fred", "Federal Reserve Economic Data", "Federal Reserve Bank of St. Louis",
        ("US", "global"), ("economy", "finance", "prices", "labor", "rates"),
        "REST", "JSON", "https://api.stlouisfed.org/fred",
        "https://fred.stlouisfed.org/docs/api/fred/",
        "api_key",
        "implemented",
        "A user/deployment-managed API key is required; never embed it in source data.",
    ),
    StatisticalProvider(
        "imf_sdmx", "IMF Data", "International Monetary Fund",
        ("global",), ("economy", "finance", "prices", "trade", "debt", "balance_of_payments"),
        "SDMX REST", "SDMX 3.0 JSON", "https://sdmxcentral.imf.org/sdmx/v2",
        "https://www.imf.org/en/Data",
        "none_or_provider_policy",
        "implemented",
        "Bounded SDMX transport and normalization are implemented.",
    ),
    StatisticalProvider(
        "oecd", "OECD Data Explorer", "Organisation for Economic Co-operation and Development",
        ("global", "OECD"), ("economy", "labor", "education", "health", "trade", "environment"),
        "SDMX REST", "SDMX", "https://sdmx.oecd.org/public/rest",
        "https://www.oecd.org/en/data/insights/data-explainers/2024/09/api.html",
        "none",
        "implemented",
        "Dataset discovery and provider-specific constraints remain dataset-dependent.",
    ),
    StatisticalProvider(
        "undata", "UNdata", "United Nations Statistics Division",
        ("global",), ("population", "economy", "trade", "energy", "environment", "social"),
        "SDMX REST", "CSV", "https://data.un.org/legacy/ws/rest/data",
        "https://data.un.org/",
        "none",
        "implemented",
        "CSV dataflow extraction and canonical normalization are implemented.",
    ),
    StatisticalProvider(
        "ckan", "CKAN open-data portals", "Multiple public institutions",
        ("global",), ("government", "economy", "environment", "transport", "health"),
        "CKAN REST", "JSON/CSV", None,
        "https://docs.ckan.org/en/2.10/api/",
        "varies",
        "implemented",
        "Generic client exists; every portal remains a separately reviewed source.",
    ),
    StatisticalProvider(
        "ilo_stat", "ILOSTAT", "International Labour Organization",
        ("global",), ("labor", "wages", "employment", "unemployment", "social_protection"),
        "SDMX REST / bulk", "SDMX/CSV", "https://sdmx.ilo.org/rest",
        "https://ilostat.ilo.org/data/",
        "none_or_provider_policy",
        "candidate",
        "Bounded CSV client and canonical observation adapter are wired; "
        "endpoint remains disabled pending policy review.",
    ),
    StatisticalProvider(
        "faostat", "FAOSTAT", "Food and Agriculture Organization of the UN",
        ("global",), ("agriculture", "food", "land", "forestry", "fisheries", "prices"),
        "REST / bulk", "JSON/CSV", "https://faostatservices.fao.org/api/v1",
        "https://www.fao.org/faostat/en/docs/redoc-static.html",
        "bearer_token",
        "candidate",
        "2026 API portal documents bearer-authenticated domain queries and CSV/JSON outputs. "
        "A bounded read-only CSV transport, canonical observation adapter, policy-gated "
        "service, and worker dispatch are implemented. The endpoint remains candidate-only "
        "until a reviewed source policy and a worker-side bearer token are configured. "
        "Use explicit domain slices only. Bulk archives are intentionally unsupported; "
        "verify applicable FAO terms and dataset-specific reuse rights before storage "
        "or redistribution.",
    ),
    StatisticalProvider(
        "who_gho", "Global Health Observatory", "World Health Organization",
        ("global",), ("health", "mortality", "disease", "health_systems"),
        "OData REST", "JSON", None,
        "https://www.who.int/data/gho/info/gho-odata-api",
        "none",
        "review_required",
        "Legacy GHO OData is deprecated; review the replacement xMart API before use.",
    ),
    StatisticalProvider(
        "unesco_uis", "UIS Data Browser", "UNESCO Institute for Statistics",
        ("global",), ("education", "science", "culture", "technology"),
        "API / bulk", "SDMX/CSV", None,
        "https://uis.unesco.org/en/data",
        "varies",
        "candidate",
        "Candidate only; identify a supported machine interface and dataset-specific terms.",
    ),
    StatisticalProvider(
        "unctad", "UNCTAD Data Hub", "United Nations Trade and Development",
        ("global",), ("trade", "investment", "shipping", "development", "debt"),
        "API / bulk", "varies", None,
        "https://unctadstat.unctad.org/",
        "varies",
        "candidate",
        "Candidate only; confirm currently supported API/bulk interfaces and terms.",
    ),
    StatisticalProvider(
        "unep", "UNEP data and indicators", "United Nations Environment Programme",
        ("global",), ("environment", "climate", "pollution", "biodiversity", "resources"),
        "API / bulk", "CSV/JSON/geospatial", None,
        "https://www.unep.org/explore-topics",
        "varies",
        "review_required",
        "Discovery entry only; datasets are distributed across multiple UNEP programmes.",
    ),
    StatisticalProvider(
        "iea", "International Energy Agency Data", "International Energy Agency",
        ("global",), ("energy", "electricity", "oil", "gas", "emissions"),
        "API / bulk", "varies", None,
        "https://www.iea.org/data-and-statistics",
        "subscription_or_dataset_specific", "review_required",
        "Do not assume open access; verify dataset entitlement and redistribution rights.",
    ),
    StatisticalProvider(
        "ons_uk", "Office for National Statistics", "UK Office for National Statistics",
        ("GB",), ("population", "economy", "labor", "prices", "trade"),
        "REST / bulk", "JSON/CSV", "https://api.beta.ons.gov.uk/v1",
        "https://developer.ons.gov.uk/",
        "none",
        "candidate",
        "Candidate national-statistics integration; verify current API and dataset terms.",
    ),
    StatisticalProvider(
        "statcan", "Statistics Canada", "Statistics Canada",
        ("CA",), ("population", "economy", "labor", "trade", "health", "environment"),
        "REST / bulk", "JSON/CSV", "https://www150.statcan.gc.ca/t1/wds",
        "https://www.statcan.gc.ca/en/developers/wds",
        "none",
        "candidate",
        "Candidate national-statistics integration; use the official WDS contract.",
    ),
    StatisticalProvider(
        "abs_au", "Australian Bureau of Statistics", "Australian Bureau of Statistics",
        ("AU",), ("population", "economy", "labor", "trade", "prices"),
        "API / bulk", "JSON/CSV", None,
        "https://www.abs.gov.au/about/data-services/application-programming-interfaces-apis",
        "none_or_provider_policy",
        "candidate",
        "Candidate; validate current API access and catalogue identifiers.",
    ),
    StatisticalProvider(
        "ine_es", "Instituto Nacional de Estadística", "INE Spain",
        ("ES",), ("population", "economy", "labor", "prices", "trade"),
        "REST", "JSON/CSV", "https://servicios.ine.es/wstempus/js",
        "https://www.ine.es/dyngs/IOE/en/operacion.htm?numinv=",
        "none", "candidate", "Candidate; confirm endpoint version, language and series metadata.",
    ),
    StatisticalProvider(
        "stats_nz", "Stats NZ", "Stats New Zealand",
        ("NZ",), ("population", "economy", "labor", "trade", "environment"),
        "API / bulk", "CSV/JSON", None,
        "https://www.stats.govt.nz/large-datasets/",
        "none_or_provider_policy",
        "candidate",
        "Candidate; select official bulk/API products with explicit terms.",
    ),
    StatisticalProvider(
        "ukrstat", "State Statistics Service of Ukraine", "Derzhstat Ukraine",
        ("UA",), ("population", "economy", "labor", "agriculture", "prices", "trade"),
        "API / bulk", "XLSX/CSV/JSON", None,
        "https://ukrstat.gov.ua/",
        "varies",
        "candidate",
        "Candidate; catalogue public datasets and verify machine access and reuse conditions.",
    ),
)


def list_statistical_providers(
    *,
    region: str | None = None,
    domain: str | None = None,
    status: IntegrationStatus | None = None,
    query: str | None = None,
) -> tuple[StatisticalProvider, ...]:
    """Return a stable filtered provider inventory without enabling ingestion."""
    normalized_region = region.casefold() if region else None
    normalized_domain = domain.casefold() if domain else None
    normalized_query = query.casefold().strip() if query else None
    if status is not None and status not in {"implemented", "candidate", "review_required"}:
        raise ValueError("unknown integration status")

    matches = []
    for provider in _PROVIDERS:
        if status and provider.integration_status != status:
            continue
        if normalized_region and normalized_region not in {
            item.casefold() for item in provider.regions
        }:
            continue
        if normalized_domain and normalized_domain not in {
            item.casefold() for item in provider.domains
        }:
            continue
        if normalized_query:
            searchable = " ".join(
                (provider.provider_id, provider.name, provider.publisher, *provider.domains)
            ).casefold()
            if normalized_query not in searchable:
                continue
        matches.append(provider)
    return tuple(sorted(matches, key=lambda item: (item.integration_status, item.name.casefold())))


def validate_statistical_catalog() -> None:
    """Fail fast on duplicate IDs, malformed metadata and unsafe non-HTTPS links."""
    ids: set[str] = set()
    for provider in _PROVIDERS:
        if provider.provider_id in ids:
            raise ValueError(f"duplicate statistical provider id: {provider.provider_id}")
        ids.add(provider.provider_id)
        if not provider.name.strip() or not provider.publisher.strip():
            raise ValueError(f"provider {provider.provider_id} has missing identity metadata")
        if not provider.regions or not provider.domains:
            raise ValueError(f"provider {provider.provider_id} has no coverage metadata")
        for url in (provider.endpoint_url, provider.documentation_url):
            if url is not None and not url.startswith("https://"):
                raise ValueError(f"provider {provider.provider_id} has a non-HTTPS URL")
        if provider.integration_status == "implemented" and not provider.documentation_url:
            raise ValueError(f"implemented provider {provider.provider_id} needs documentation")
