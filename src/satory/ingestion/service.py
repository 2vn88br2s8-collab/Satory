import hashlib
from dataclasses import dataclass
from uuid import UUID

from satory.ingestion.models import FetchResult, SourceFetchError
from satory.ingestion.repository import PostgresIngestionRepository, SourceEndpoint
from satory.ingestion.rss import RSSAdapter
from satory.ingestion.storage import FileObjectStore


@dataclass(frozen=True, slots=True)
class IngestionSummary:
    fetch_run_id: UUID
    status: str
    items_seen: int
    items_saved: int
    raw_storage_uri: str | None


class RSSIngestionService:
    def __init__(
        self,
        repository: PostgresIngestionRepository,
        adapter: RSSAdapter,
        object_store: FileObjectStore,
    ) -> None:
        self._repository = repository
        self._adapter = adapter
        self._object_store = object_store

    async def fetch_endpoint(self, endpoint_id: UUID) -> IngestionSummary:
        endpoint = self._repository.get_enabled_endpoint(endpoint_id)
        fetch_run_id = self._repository.start_fetch_run(endpoint)

        try:
            result = await self._adapter.fetch(
                endpoint.url,
                etag=endpoint.config.get("etag"),
                last_modified=endpoint.config.get("last_modified"),
            )
            if result.status == "not_modified":
                self._repository.finish_not_modified(endpoint, fetch_run_id, result)
                return IngestionSummary(fetch_run_id, "not_modified", 0, 0, None)

            if result.raw_payload is None:
                raise SourceFetchError("Successful feed response has no payload")

            digest = hashlib.sha256(result.raw_payload).hexdigest()
            suffix = "atom" if (result.media_type or "").lower().find("atom") >= 0 else "xml"
            storage_uri = self._object_store.put(
                f"{endpoint.source_id}/{digest}.{suffix}",
                result.raw_payload,
            )
            saved = self._repository.persist_success(
                endpoint,
                fetch_run_id,
                result,
                storage_uri,
            )
            return IngestionSummary(
                fetch_run_id,
                "succeeded",
                len(result.items),
                saved,
                storage_uri,
            )
        except Exception as exc:
            status_code = exc.status_code if isinstance(exc, SourceFetchError) else None
            error_code = f"HTTP_{status_code}" if status_code else "INGESTION_ERROR"
            try:
                self._repository.fail_fetch_run(
                    fetch_run_id,
                    error_code=error_code,
                    error_detail=str(exc),
                    http_status=status_code,
                )
            except Exception as record_error:
                exc.add_note(f"Could not record failed fetch run: {record_error}")
            raise
