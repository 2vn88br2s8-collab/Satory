"""Bounded ILOSTAT SDMX CSV data client.

The client fetches only an explicitly selected dataflow and series key. It does not
activate a source, persist payloads, or infer licensing/retention permissions.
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

ILOSTAT_HOST = "sdmx.ilo.org"
ILOSTAT_BASE_URL = "https://sdmx.ilo.org/rest"
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_OBSERVATIONS = 100_000
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.+,-]{1,256}\Z")
_PERIOD = re.compile(r"(?:\d{4}|\d{4}-(?:Q[1-4]|S[1-2]|W\d{2}|\d{2})|\d{4}-\d{2}-\d{2})\Z")


@dataclass(frozen=True, slots=True)
class ILOSTATResult:
    flow_ref: str
    series_key: str
    provider_ref: str
    observations: tuple[dict[str, str], ...]
    columns: tuple[str, ...]
    raw_payload: bytes
    fetched_at: datetime


def parse_ilostat_csv(
    payload: bytes, *, max_observations: int
) -> tuple[tuple[str, ...], tuple[dict[str, str], ...]]:
    if not payload:
        raise SourceFetchError("ILOSTAT returned an empty CSV payload", retryable=False)
    try:
        text = payload.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text, newline=""))
        columns = tuple(reader.fieldnames or ())
        if not columns or len(set(columns)) != len(columns):
            raise SourceFetchError("ILOSTAT CSV has missing or duplicate columns")
        observations: list[dict[str, str]] = []
        for row in reader:
            if None in row:
                raise SourceFetchError("ILOSTAT CSV row has more fields than its header")
            if len(observations) >= max_observations:
                raise SourceFetchError(
                    "ILOSTAT response exceeds the configured observation limit",
                    retryable=False,
                )
            observations.append({key: value or "" for key, value in row.items()})
    except (UnicodeDecodeError, csv.Error) as exc:
        raise SourceFetchError("ILOSTAT response is not valid UTF-8 CSV") from exc
    return columns, tuple(observations)


class ILOSTATDataClient:
    """Fetch a bounded ILOSTAT dataflow slice over a fixed, DNS-pinned host."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_observations: int = 10_000,
    ) -> None:
        if not 1 <= max_response_bytes <= MAX_RESPONSE_BYTES:
            raise ValueError("ILOSTAT response byte limit is outside the allowed range")
        if not 1 <= max_observations <= MAX_OBSERVATIONS:
            raise ValueError("ILOSTAT observation limit is outside the allowed range")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes
        self._max_observations = max_observations

    async def fetch_data(
        self,
        flow_ref: str,
        *,
        series_key: str = "all",
        provider_ref: str = "all",
        start_period: str | None = None,
        end_period: str | None = None,
    ) -> ILOSTATResult:
        for value, label in (
            (flow_ref, "flow reference"),
            (series_key, "series key"),
            (provider_ref, "provider reference"),
        ):
            if not _IDENTIFIER.fullmatch(value):
                raise ValueError(f"Invalid ILOSTAT {label}")
        if start_period is not None and not _PERIOD.fullmatch(start_period):
            raise ValueError("Invalid ILOSTAT start period")
        if end_period is not None and not _PERIOD.fullmatch(end_period):
            raise ValueError("Invalid ILOSTAT end period")
        if start_period and end_period and start_period > end_period:
            raise ValueError("ILOSTAT start period must not exceed end period")

        path = "/data/{}/{}/{}".format(
            quote(flow_ref, safe=","),
            quote(series_key, safe=",.+-"),
            quote(provider_ref, safe=","),
        )
        params: dict[str, Any] = {
            "format": "csv",
            "firstNObservations": self._max_observations,
        }
        if start_period:
            params["startPeriod"] = start_period
        if end_period:
            params["endPeriod"] = end_period

        request_client = self._client
        owns_request_client = False
        try:
            if self._pin_dns:
                try:
                    addresses = await self._resolver(ILOSTAT_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "ILOSTAT host failed public DNS validation",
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
                f"{ILOSTAT_BASE_URL}{path}",
                params=params,
                headers={
                    "Accept": "text/csv",
                    "Accept-Language": "en",
                    "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                },
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise SourceFetchError(
                        "ILOSTAT redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"ILOSTAT returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=response.status_code in {408, 425, 429}
                        or response.status_code >= 500,
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "ILOSTAT response exceeds the configured byte limit",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    body.extend(chunk)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("ILOSTAT request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        raw_payload = bytes(body)
        columns, observations = parse_ilostat_csv(
            raw_payload,
            max_observations=self._max_observations,
        )
        return ILOSTATResult(
            flow_ref=flow_ref,
            series_key=series_key,
            provider_ref=provider_ref,
            observations=observations,
            columns=columns,
            raw_payload=raw_payload,
            fetched_at=datetime.now(UTC),
        )
