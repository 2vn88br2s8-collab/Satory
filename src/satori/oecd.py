"""OECD SDMX REST CSV client using the shared dimensional CSV normalizer."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

from satori.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satori.ingestion.models import SourceFetchError
from satori.undata import (
    MAX_RESPONSE_BYTES,
    MAX_ROWS,
    UNDataResult,
    parse_undata_csv,
)

OECD_HOST = "sdmx.oecd.org"
OECD_BASE_URL = "https://sdmx.oecd.org/public/rest"


class OECDStatisticsClient:
    """Fetch OECD public SDMX CSV datasets; no API key is required."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        pin_dns: bool = True,
        resolver=resolve_public_host,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_rows: int = MAX_ROWS,
    ) -> None:
        if max_response_bytes < 1 or max_rows < 1:
            raise ValueError("OECD safety limits must be positive")
        self._client = client
        self._pin_dns = pin_dns
        self._resolver = resolver
        self._max_response_bytes = max_response_bytes
        self._max_rows = max_rows

    async def fetch_dataset(
        self,
        dataflow_ref: str,
        *,
        series_key: str,
        start_period: str | None = None,
        end_period: str | None = None,
    ) -> UNDataResult:
        if not re.fullmatch(
            r"[A-Za-z0-9_.@-]+,[A-Za-z0-9_.@-]+,[A-Za-z0-9_.@-]+",
            dataflow_ref,
        ):
            raise ValueError("OECD dataflow reference must be agency,dataset,version")
        if not series_key or not re.fullmatch(r"[A-Za-z0-9_.+*-]+", series_key):
            raise ValueError("OECD SDMX series key contains invalid characters")
        for period in (start_period, end_period):
            if period is not None and not re.fullmatch(
                r"\d{4}(?:-?(?:Q[1-4]|S[1-2]|M?(?:0[1-9]|1[0-2])))?",
                period,
                re.IGNORECASE,
            ):
                raise ValueError("OECD period selector is invalid")
        if start_period and end_period and start_period > end_period:
            raise ValueError("OECD start period must not exceed end period")

        url = (
            f"{OECD_BASE_URL}/data/{quote(dataflow_ref, safe=',.@-')}/"
            f"{quote(series_key, safe='.+*-')}"
        )
        params = {
            "format": "csvfilewithlabels",
            "dimensionAtObservation": "AllDimensions",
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
                    addresses = await self._resolver(OECD_HOST, 443)
                except ValueError as exc:
                    raise SourceFetchError(
                        "OECD API host failed public DNS validation",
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
                    "Accept": "text/csv",
                    "User-Agent": "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
                },
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise SourceFetchError(
                        "OECD API redirects are disabled",
                        status_code=response.status_code,
                        retryable=False,
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"OECD API returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=response.status_code in {408, 425, 429}
                        or response.status_code >= 500,
                    ) from exc
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            "OECD response exceeds the configured byte limit",
                            status_code=response.status_code,
                            retryable=False,
                        )
                    body.extend(chunk)
                fetched_at = datetime.now(UTC)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError("OECD API request failed", retryable=True) from exc
        finally:
            if owns_request_client and request_client is not None:
                await request_client.aclose()

        filters = {
            key: value
            for key, value in (
                ("startPeriod", start_period),
                ("endPeriod", end_period),
            )
            if value is not None
        }
        filters["dimensionAtObservation"] = "AllDimensions"
        metadata, observations = parse_undata_csv(
            bytes(body),
            dataflow_id=dataflow_ref,
            series_key=series_key,
            max_rows=self._max_rows,
            provider="OECD",
        )
        return UNDataResult(
            dataflow_id=dataflow_ref,
            series_key=series_key,
            filters=filters,
            provider_metadata=metadata,
            observations=tuple(observations),
            raw_payload=bytes(body),
            fetched_at=fetched_at,
        )
