import argparse
import asyncio
import json
from dataclasses import asdict
from uuid import UUID

import httpx

from satory.core.config import get_settings
from satory.db import get_ingestion_engine
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.rss import RSSAdapter
from satory.ingestion.service import RSSIngestionService
from satory.ingestion.storage import create_object_store


async def _run(endpoint_id: UUID) -> None:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as client:
        service = RSSIngestionService(
            PostgresIngestionRepository(get_ingestion_engine()),
            RSSAdapter(client, pin_dns=True),
            create_object_store(settings),
        )
        summary = await service.fetch_endpoint(endpoint_id)
    print(json.dumps(asdict(summary), default=str, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch one enabled Satory RSS/Atom endpoint.")
    parser.add_argument("--endpoint-id", required=True, type=UUID)
    args = parser.parse_args()
    asyncio.run(_run(args.endpoint_id))


if __name__ == "__main__":
    main()
