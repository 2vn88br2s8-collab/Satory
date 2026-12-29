"""Public IMF SDMX Central structure discovery (metadata only)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import SourceFetchError

IMF_SDMX_HOST = "sdmxcentral.imf.org"
IMF_SDMX_BASE_URL = "https://sdmxcentral.imf.org/sdmx/v2"
MAX_RESPONSE_BYTES = 20 * 1024 * 1024


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(node: Any, name: str) -> list[Any]:
    return [child for child in node if _local_name(child.tag) == name]


def _descendants(node: Any, name: str) -> list[Any]:
    return [child for child in node.iter() if _local_name(child.tag) == name]


def _text(node: Any, name: str) -> str | None:
    values = _children(node, name)
    if not values:
        return None
    value = "".join(values[0].itertext()).strip()
    return value or None


def _localized_name(node: Any, language: str = "en") -> str | None:
    names = _descendants(node, "Name")
    if not names:
        return None
    for item in names:
        lang = next(
            (value for key, value in item.attrib.items() if _local_name(key) == "lang"),
            "",
        )
        if lang.lower().startswith(language.lower()):
            return "".join(item.itertext()).strip() or None
    return "".join(names[0].itertext()).strip() or None


@dataclass(frozen=True, slots=True)
class IMFDataflow:
    agency_id: str
    id: str
    version: str
    name: str | None
    description: str | None
    data_structure_agency: str | None
    data_structure_id: str | None
    data_structure_version: str | None


@dataclass(frozen=True, slots=True)
class SDMXCodeList:
    agency_id: str
    id: str
    version: str
    codes: dict[str, str]


@dataclass(frozen=True, slots=True)
class SDMXDimension:
    id: str
    position: int
    codelist_agency: str | None
    codelist_id: str | None
    codelist_version: str | None
    is_time_dimension: bool


@dataclass(frozen=True, slots=True)
class SDMXDataStructure:
    agency_id: str
    id: str
    version: str
    dimensions: tuple[SDMXDimension, ...]
    codelists: dict[str, SDMXCodeList]


@dataclass(frozen=True, slots=True)
class IMFSDMXStructureResult:
    dataflows: tuple[IMFDataflow, ...]
    data_structures: tuple[SDMXDataStructure, ...]
    fetched_at: datetime


def parse_imf_sdmx_structure(payload: bytes) -> IMFSDMXStructureResult:
    try:
        root = ElementTree.fromstring(payload)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise SourceFetchError("IMF SDMX structure is not safe, well-formed XML") from exc

    dataflows: list[IMFDataflow] = []
    for node in _descendants(root, "Dataflow"):
        structure_ref = next(
            (
                ref
                for ref in _descendants(node, "Ref")
                if ref.attrib.get("class", "").lower() == "datastructure"
            ),
            None,
        )
        dataflows.append(
            IMFDataflow(
                agency_id=node.attrib.get("agencyID", ""),
                id=node.attrib.get("id", ""),
                version=node.attrib.get("version", ""),
                name=_localized_name(node),
                description=_text(node, "Description"),
                data_structure_agency=(
                    structure_ref.attrib.get("agencyID") if structure_ref is not None else None
                ),
                data_structure_id=(
                    structure_ref.attrib.get("id") if structure_ref is not None else None
                ),
                data_structure_version=(
                    structure_ref.attrib.get("version") if structure_ref is not None else None
                ),
            )
        )

    codelists: dict[str, SDMXCodeList] = {}
    for node in _descendants(root, "Codelist"):
        codes: dict[str, str] = {}
        for code in _descendants(node, "Code"):
            code_id = code.attrib.get("id")
            if code_id:
                codes[code_id] = _localized_name(code) or code_id
        codelist = SDMXCodeList(
            agency_id=node.attrib.get("agencyID", ""),
            id=node.attrib.get("id", ""),
            version=node.attrib.get("version", ""),
            codes=codes,
        )
        codelists[f"{codelist.agency_id}:{codelist.id}:{codelist.version}"] = codelist

    structures: list[SDMXDataStructure] = []
    for node in _descendants(root, "DataStructure"):
        dimension_list = next(
            (child for child in _descendants(node, "DimensionList")),
            None,
        )
        dimensions: list[SDMXDimension] = []
        if dimension_list is not None:
            for fallback_position, dimension in enumerate(dimension_list, start=1):
                local = _local_name(dimension.tag)
                if local not in {"Dimension", "TimeDimension"}:
                    continue
                local_representation = next(
                    (child for child in _descendants(dimension, "LocalRepresentation")),
                    None,
                )
                reference = None
                if local_representation is not None:
                    reference = next(
                        (child for child in _descendants(local_representation, "Ref")),
                        None,
                    )
                try:
                    position = int(dimension.attrib.get("position", fallback_position))
                except ValueError as exc:
                    raise SourceFetchError("IMF SDMX dimension position is invalid") from exc
                dimensions.append(
                    SDMXDimension(
                        id=dimension.attrib.get("id", ""),
                        position=position,
                        codelist_agency=(
                            reference.attrib.get("agencyID") if reference is not None else None
                        ),
                        codelist_id=(
                            reference.attrib.get("id") if reference is not None else None
                        ),
                        codelist_version=(
                            reference.attrib.get("version") if reference is not None else None
                        ),
                        is_time_dimension=local == "TimeDimension",
                    )
                )
        structures.append(
            SDMXDataStructure(
                agency_id=node.attrib.get("agencyID", ""),
                id=node.attrib.get("id", ""),
                version=node.attrib.get("version", ""),
                dimensions=tuple(sorted(dimensions, key=lambda item: item.position)),
                codelists=codelists.copy(),
            )
        )

    if not dataflows and not structures and not codelists:
        raise SourceFetchError("IMF SDMX structure response contains no recognized structures")
    return IMFSDMXStructureResult(
        dataflows=tuple(dataflows),
        data_structures=tuple(structures),
        fetched_at=datetime.now(UTC),
    )


def build_imf_series_key(
    data_structure: SDMXDataStructure,
    selections: dict[str, str | list[str]],
) -> str:
    known_dimensions = {dimension.id for dimension in data_structure.dimensions}
    unknown = set(selections) - known_dimensions
    if unknown:
        raise ValueError(f"Unknown IMF SDMX dimensions: {', '.join(sorted(unknown))}")

    segments: list[str] = []
    for dimension in data_structure.dimensions:
        selected = selections.get(dimension.id, "")
        values = ([selected] if selected else []) if isinstance(selected, str) else selected
        if not isinstance(values, list) or any(
            not isinstance(value, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", value)
            for value in values
        ):
            raise ValueError(f"Invalid IMF SDMX selection for {dimension.id}")
        if dimension.codelist_id and values:
            key = (
                f"{dimension.codelist_agency}:"
                f"{dimension.codelist_id}:{dimension.codelist_version}"
            )
            codelist = data_structure.codelists.get(key)
            if codelist and any(value not in codelist.codes for value in values):
                raise ValueError(f"Unknown code selected for IMF SDMX dimension {dimension.id}")
        segments.append("+".join(values))
    return ".".join(segments)


class IMFSDMXStructureClient:
    """Discover public IMF SDMX dataflows, DSDs and codelists; no data endpoint."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("IMF SDMX response limit must be positive")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes

    async def fetch_structure(
        self,
        resource: str,
        *,
        agency: str = "all",
        resource_id: str = "all",
        version: str = "+",
        item_id: str | None = None,
        references: str = "none",
    ) -> IMFSDMXStructureResult:
        allowed_resources = {
            "dataflow", "datastructure", "codelist", "conceptscheme",
            "agencyscheme", "structure",
        }
        if resource not in allowed_resources:
            raise ValueError("Unsupported IMF SDMX structure resource")
        for value, label in (
            (agency, "agency"),
            (resource_id, "resource identifier"),
            (version, "version"),
        ):
            if not re.fullmatch(r"[A-Za-z0-9_.+-]+", value):
                raise ValueError(f"Invalid IMF SDMX {label}")
        if item_id is not None and not re.fullmatch(r"[A-Za-z0-9_.+-]+", item_id):
            raise ValueError("Invalid IMF SDMX item identifier")
        if references not in {"none", "children", "descendants", "all"}:
            raise ValueError("Invalid IMF SDMX references selector")

        path = (
            f"/structure/{resource}/{quote(agency, safe='')}/"
            f"{quote(resource_id, safe='')}/{quote(version, safe='+')}/"
        )
        if item_id:
            path += quote(item_id, safe="")
        params = {"format": "sdmx-3.0", "references": references}
        url = f"{IMF_SDMX_BASE_URL}{path}"
        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(IMF_SDMX_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "IMF SDMX host failed public DNS validation",
                        retryable=False,
                    ) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(60.0, connect=5.0),
                )
                owns_request_client = True
            if request_client is None:
                request_client = httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(60.0, connect=5.0),
                )
                owns_request_client = True

            async with request_client.stream(
                "GET",
                url,
                params=params,
                headers={
                    "Accept": "application/vnd.sdmx.structure+xml;version=3.0",
                    "Accept-Language": "en",
                    "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                },
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise SourceFetchError(
                        "IMF SDMX redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"IMF SDMX returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=response.status_code in {408, 425, 429}
                        or response.status_code >= 500,
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "IMF SDMX structure exceeds the configured byte limit",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    body.extend(chunk)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("IMF SDMX request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        return parse_imf_sdmx_structure(bytes(body))
