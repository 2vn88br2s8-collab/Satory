#!/usr/bin/env python3
"""Read-only live smoke test for the official IMF SDMX 3.0 data API.

This deliberately stops after fetching and normalizing observations. It does not
write to PostgreSQL, object storage, or the ingestion scheduler.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from decimal import Decimal

from satory.imf_data import IMFDataClient
from satory.imf_normalizer import normalize_imf_data_message
from satory.ingestion.models import SourceFetchError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agency", default="IMF.STA")
    parser.add_argument("--dataflow", default="CPI")
    parser.add_argument("--series-key", default="USA.CPI._T.IX.M")
    parser.add_argument("--start-period")
    parser.add_argument("--end-period")
    parser.add_argument(
        "--attributes",
        choices=("none", "obs", "series", "dataset", "dsd", "all"),
        default="dsd",
    )
    parser.add_argument("--sample-size", type=int, default=3)
    return parser


async def _run(args: argparse.Namespace) -> dict[str, object]:
    result = await IMFDataClient().fetch_data(
        args.agency,
        args.dataflow,
        series_key=args.series_key,
        start_period=args.start_period,
        end_period=args.end_period,
        attributes=args.attributes,
    )
    observations = normalize_imf_data_message(result.data_message)
    if not observations:
        raise RuntimeError("IMF returned a valid SDMX message with zero observations")

    sample = []
    for item in observations[: args.sample_size]:
        sample.append(
            {
                "period": item.period,
                "value": str(item.value) if isinstance(item.value, Decimal) else item.value,
                "measure_code": item.measure_code,
                "dimensions": item.dimensions,
                "attributes": item.attributes,
            }
        )
    return {
        "status": "PASS",
        "provider": "IMF",
        "api": "SDMX 3.0",
        "agency": result.agency,
        "dataflow": result.dataflow_id,
        "series_key": result.series_key,
        "fetched_at": result.fetched_at.isoformat(),
        "raw_payload_bytes": len(result.raw_payload),
        "raw_payload_sha256": hashlib.sha256(result.raw_payload).hexdigest(),
        "normalized_observations": len(observations),
        "sample": sample,
        "database_writes": 0,
    }


def main() -> int:
    args = _parser().parse_args()
    if args.sample_size < 0:
        _parser().error("--sample-size must be zero or greater")
    try:
        report = asyncio.run(_run(args))
    except SourceFetchError as exc:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "error": str(exc),
                    "http_status": exc.status_code,
                    "retryable": exc.retryable,
                    "database_writes": 0,
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2
    except (RuntimeError, ValueError) as exc:
        print(
            json.dumps(
                {"status": "FAIL", "error": str(exc), "database_writes": 0},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
