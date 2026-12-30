import hashlib
import json
from collections.abc import Iterator

from sqlalchemy import Engine, text


class DocumentExtractionService:
    """Create searchable text chunks from the permitted feed title and summary."""

    def __init__(self, engine: Engine, *, max_chunk_chars: int = 2000, overlap_chars: int = 150):
        self._engine = engine
        self._max_chunk_chars = max(256, max_chunk_chars)
        self._overlap_chars = min(max(0, overlap_chars), self._max_chunk_chars // 2)

    def process_version(self, version_id) -> int:
        with self._engine.begin() as connection:
            version = connection.execute(
                text(
                    """
                    SELECT id, title, body_text, metadata, extraction_status
                    FROM osint.document_versions
                    WHERE id = :version_id
                    FOR UPDATE
                    """
                ),
                {"version_id": version_id},
            ).mappings().first()
            if version is None:
                raise LookupError("Document version was not found")

            if version["extraction_status"] == "succeeded":
                return connection.execute(
                    text(
                        """
                        SELECT count(*)
                        FROM osint.document_chunks
                        WHERE document_version_id = :version_id
                        """
                    ),
                    {"version_id": version_id},
                ).scalar_one()

            source_text = "\n\n".join(
                value.strip()
                for value in (version["title"], version["body_text"])
                if value and value.strip()
            )
            chunks = list(self._split(source_text))
            if not chunks:
                metadata = dict(version["metadata"] or {})
                metadata.update(
                    {
                        "extraction_method": "feed_title_summary",
                        "extraction_note": "No text content was available in the source feed.",
                    }
                )
                connection.execute(
                    text(
                        """
                        UPDATE osint.document_versions
                        SET extraction_status = 'skipped',
                            metadata = CAST(:metadata AS jsonb)
                        WHERE id = :version_id
                        """
                    ),
                    {"version_id": version_id, "metadata": json.dumps(metadata)},
                )
                return 0

            for index, (chunk_text, char_start, char_end) in enumerate(chunks):
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.document_chunks (
                            document_version_id, chunk_index, text_content,
                            char_start, char_end, token_count, content_hash
                        )
                        VALUES (
                            :version_id, :chunk_index, :text_content,
                            :char_start, :char_end, :token_count, :content_hash
                        )
                        ON CONFLICT (document_version_id, chunk_index)
                        DO UPDATE SET
                            text_content = EXCLUDED.text_content,
                            char_start = EXCLUDED.char_start,
                            char_end = EXCLUDED.char_end,
                            token_count = EXCLUDED.token_count,
                            content_hash = EXCLUDED.content_hash
                        """
                    ),
                    {
                        "version_id": version_id,
                        "chunk_index": index,
                        "text_content": chunk_text,
                        "char_start": char_start,
                        "char_end": char_end,
                        "token_count": len(chunk_text.split()),
                        "content_hash": hashlib.sha256(
                            chunk_text.encode("utf-8")
                        ).digest(),
                    },
                )

            metadata = dict(version["metadata"] or {})
            metadata.update(
                {
                    "extraction_method": "feed_title_summary",
                    "chunk_count": len(chunks),
                    "full_article_fetched": False,
                }
            )
            connection.execute(
                text(
                    """
                    UPDATE osint.document_versions
                    SET extraction_status = 'succeeded',
                        metadata = CAST(:metadata AS jsonb)
                    WHERE id = :version_id
                    """
                ),
                {"version_id": version_id, "metadata": json.dumps(metadata)},
            )
            return len(chunks)

    def _split(self, value: str) -> Iterator[tuple[str, int, int]]:
        start = 0
        while start < len(value):
            end = min(start + self._max_chunk_chars, len(value))
            if end < len(value):
                boundary = value.rfind(" ", start + self._max_chunk_chars // 2, end)
                if boundary > start:
                    end = boundary

            raw_chunk = value[start:end]
            chunk_text = raw_chunk.strip()
            if chunk_text:
                leading = len(raw_chunk) - len(raw_chunk.lstrip())
                char_start = start + leading
                yield chunk_text, char_start, char_start + len(chunk_text)

            if end >= len(value):
                break
            start = max(end - self._overlap_chars, start + 1)
