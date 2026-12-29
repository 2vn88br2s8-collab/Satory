import argparse
import json
from uuid import UUID

from satory.db import get_admin_engine
from satory.ingestion.registry import SourceRegistryRepository


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the Satory source registry.")
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="Register a disabled candidate source endpoint.")
    add.add_argument("--name", required=True)
    add.add_argument("--source-type", required=True)
    add.add_argument("--endpoint-url", required=True)
    add.add_argument("--access-method", choices=("rss", "atom", "rest"), default="rss")
    add.add_argument(
        "--format",
        choices=(
            "rss", "atom", "xml", "geojson", "firms_csv",
            "worldbank_json", "eurostat_jsonstat", "undata_sdmx_csv",
            "oecd_sdmx_csv", "fred_v2_release_json", "ckan_catalog_json",
        ),
        default="rss",
    )
    add.add_argument("--poll-seconds", type=int, default=3600)
    add.add_argument("--country-code")
    add.add_argument("--language")

    approve = commands.add_parser("approve", help="Approve storage terms and activate a source.")
    approve.add_argument("--source-id", required=True, type=UUID)
    approve.add_argument("--terms-url", required=True)
    approve.add_argument("--robots-policy", choices=("allow", "not_applicable"), required=True)
    approve.add_argument("--allow-raw-feed-storage", action="store_true", required=True)
    approve.add_argument("--max-retention-days", type=int, default=365)
    approve.add_argument("--license-id", type=UUID)
    approve.add_argument(
        "--allow-full-text-storage",
        action="store_true",
        help="Explicitly approve full-text storage for this source.",
    )
    approve.add_argument(
        "--allowed-content-host",
        action="append",
        default=[],
        help="Exact HTTPS article hostname; repeat for additional hosts.",
    )

    args = parser.parse_args()
    repository = SourceRegistryRepository(get_admin_engine())
    if args.command == "add":
        result = repository.add_candidate(
            name=args.name,
            source_type=args.source_type,
            endpoint_url=args.endpoint_url,
            access_method=args.access_method,
            feed_format=args.format,
            poll_seconds=args.poll_seconds,
            country_code=args.country_code,
            language=args.language,
        )
        output = {"source_id": str(result.source_id), "endpoint_id": str(result.endpoint_id)}
        print(json.dumps(output))
        return

    repository.approve(
        args.source_id,
        terms_url=args.terms_url,
        robots_policy=args.robots_policy,
        allow_raw_feed_storage=args.allow_raw_feed_storage,
        max_retention_days=args.max_retention_days,
        license_id=args.license_id,
        allow_full_text_storage=args.allow_full_text_storage,
        allowed_content_hosts=args.allowed_content_host,
    )
    print(json.dumps({"source_id": str(args.source_id), "status": "active"}))


if __name__ == "__main__":
    main()
