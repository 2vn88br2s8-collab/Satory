"""Bounded, read-only FAOSTAT API client.

A bearer token is supplied at call time and is never persisted or logged. The
client only queries explicit domains and bounded dimension slices; bulk archives
are intentionally not supported here.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import SourceFetchError

FAOSTAT_HOST = "faostatservices.fao.org"
FAOSTAT_BASE_URL = "https://faostatservices.fao.org/api/v1"
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_ROWS = 10_000
_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_YEAR = re.compile(r"(?:19|20|21)\d{2}\Z")
_ALLOWED_LANGUAGES = frozenset({"en", "fr", "es"})


@dataclass(frozen=True, slots=True)
class FAOSTATResult:
    language: str
    domain_code: str
    filters: dict[str, tuple[str, ...]]
    columns: tuple[str, ...]
    observations: tuple[dict[str, str], ...]
    raw_payload: bytes
    fetched_at: datetime


def parse_faostat_csv(
    payload: bytes, *, max_rows: int = MAX_ROWS
) -> tuple[tuple[str, ...], tuple[dict[str, str], ...]]:
    if not payload:
        raise SourceFetchError("FAOSTAT returned an empty CSV payload", retryable=False)
    try:
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""))
        columns = tuple((name or "").strip() for name in (reader.fieldnames or ()))
        if not columns or any(not name for name in columns):
            raise SourceFetchError("FAOSTAT CSV has no valid header", retryable=False)
        if len(columns) != len(set(columns)):
            raise SourceFetchError("FAOSTAT CSV contains duplicate columns", retryable=False)
        rows: list[dict[str, str]] = []
        for raw in reader:
            if None in raw:
                raise SourceFetchError("FAOSTAT CSV row has extra fields", retryable=False)
            if len(rows) >= max_rows:
                raise SourceFetchError(
                    "FAOSTAT response exceeds the configured row limit", retryable=False
                )
            rows.append({key: (value or "").strip() for key, value in raw.items()})
    except UnicodeDecodeError as exc:
        raise SourceFetchError("FAOSTAT response is not UTF-8 CSV", retryable=False) from exc
    except csv.Error as exc:
        raise SourceFetchError("FAOSTAT response is malformed CSV", retryable=False) from exc
    return columns, tuple(rows)


class FAOSTATDataClient:
    """Fetch a bounded FAOSTAT domain slice from the fixed official API host."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_rows: int = MAX_ROWS,
    ) -> None:
        if not 1 <= max_response_bytes <= MAX_RESPONSE_BYTES:
            raise ValueError("FAOSTAT response byte limit is outside the allowed range")
        if not 1 <= max_rows <= MAX_ROWS:
            raise ValueError("FAOSTAT row limit is outside the allowed range")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes
        self._max_rows = max_rows

    async def fetch_data(
        self,
        domain_code: str,
        *,
        bearer_token: str,
        language: str = "en",
        area: tuple[str, ...] = (),
        year: tuple[str, ...] = (),
        item: tuple[str, ...] = (),
        element: tuple[str, ...] = (),
    ) -> FAOSTATResult:
        if not _CODE.fullmatch(domain_code):
            raise ValueError("Invalid FAOSTAT domain code")
        if language not in _ALLOWED_LANGUAGES:
            raise ValueError("Unsupported FAOSTAT language")
        if (
            not isinstance(bearer_token, str)
            or not bearer_token.strip()
            or len(bearer_token) > 8192
        ):
            raise ValueError("A valid FAOSTAT bearer token is required")

        filters = {"area": area, "year": year, "item": item, "element": element}
        for name, values in filters.items():
            if not isinstance(values, tuple) or len(values) > 50:
                raise ValueError(f"FAOSTAT {name} filter must contain at most 50 codes")
            if any(not isinstance(value, str) or not _CODE.fullmatch(value) for value in values):
                raise ValueError(f"Invalid FAOSTAT {name} code")
        if any(not _YEAR.fullmatch(value) for value in year):
            raise ValueError("FAOSTAT years must be four-digit years from 1900 to 2199")

        params: dict[str, Any] = {"output_type": "csv"}
        for name, values in filters.items():
            if values:
                params[name] = ",".join(values)
        url = f"{FAOSTAT_BASE_URL}/{language}/data/{quote(domain_code, safe='')}"

        request_client = self._client
        owns_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(FAOSTAT_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "FAOSTAT host failed public DNS validation", retryable=False
                    ) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(60.0, connect=5.0),
                )
                owns_client = True
            if request_client is None:
                request_client = httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(60.0, connect=5.0),
                )
                owns_client = True

            async with request_client.stream(
                "GET",
                url,
                params=params,
                headers={
                    "Accept": "text/csv",
                    "Authorization": f"Bearer {bearer_token.strip()}",
                    "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                },
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise SourceFetchError(
                        "FAOSTAT redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"FAOSTAT returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=(
                            response.status_code in {408, 425, 429}
                            or response.status_code >= 500
                        ),
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "FAOSTAT response exceeds the configured byte limit",
                            retryable=False,
                        )
                    body.extend(chunk)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("FAOSTAT request failed", retryable=True) from exc
        finally:
            if owns_client and request_client is not None:
                await request_client.aclose()

        raw_payload = bytes(body)
        columns, observations = parse_faostat_csv(raw_payload, max_rows=self._max_rows)
        return FAOSTATResult(
            language=language,
            domain_code=domain_code,
            filters=filters,
            columns=columns,
            observations=observations,
            raw_payload=raw_payload,
            fetched_at=datetime.now(UTC),
        )
