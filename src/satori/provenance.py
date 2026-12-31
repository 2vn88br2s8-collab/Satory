"""Tamper-evident provenance primitives for source and evidence records.

This in-memory chain is a deterministic building block, not a replacement for
durable append-only database storage, signed checkpoints, or access controls.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping

_GENESIS = "0" * 64


class ProvenanceError(ValueError):
    """A provenance event is malformed or its chain cannot be verified."""


@dataclass(frozen=True, slots=True)
class ProvenanceEvent:
    sequence: int
    event_type: str
    subject_id: str
    source_uri: str
    observed_at: datetime
    payload_sha256: str
    metadata: Mapping[str, Any]
    previous_hash: str
    event_hash: str


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ProvenanceError("Provenance metadata must be finite JSON data") from exc


def payload_digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _event_hash(body: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_bytes(body)).hexdigest()


class ProvenanceChain:
    """Append-only event chain with stable canonical hashing."""

    def __init__(self) -> None:
        self._events: list[ProvenanceEvent] = []

    @property
    def events(self) -> tuple[ProvenanceEvent, ...]:
        return tuple(self._events)

    def append(
        self,
        *,
        event_type: str,
        subject_id: str,
        source_uri: str,
        payload_sha256: str,
        metadata: Mapping[str, Any] | None = None,
        observed_at: datetime | None = None,
    ) -> ProvenanceEvent:
        if not event_type.strip() or not subject_id.strip() or not source_uri.startswith("https://"):
            raise ProvenanceError("Event type, subject ID, and HTTPS source URI are required")
        if len(payload_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in payload_sha256
        ):
            raise ProvenanceError("Payload digest must be a lowercase SHA-256 hex digest")
        timestamp = observed_at or datetime.now(timezone.utc)
        if timestamp.tzinfo is None:
            raise ProvenanceError("Observed-at timestamps must include a timezone")
        safe_metadata = dict(metadata or {})
        previous_hash = self._events[-1].event_hash if self._events else _GENESIS
        sequence = len(self._events) + 1
        body = {
            "sequence": sequence,
            "event_type": event_type,
            "subject_id": subject_id,
            "source_uri": source_uri,
            "observed_at": timestamp.astimezone(timezone.utc).isoformat(),
            "payload_sha256": payload_sha256,
            "metadata": safe_metadata,
            "previous_hash": previous_hash,
        }
        event = ProvenanceEvent(
            sequence=sequence,
            event_type=event_type,
            subject_id=subject_id,
            source_uri=source_uri,
            observed_at=timestamp,
            payload_sha256=payload_sha256,
            metadata=MappingProxyType(safe_metadata),
            previous_hash=previous_hash,
            event_hash=_event_hash(body),
        )
        self._events.append(event)
        return event

    def verify(self) -> bool:
        previous_hash = _GENESIS
        for expected_sequence, event in enumerate(self._events, start=1):
            if event.sequence != expected_sequence or event.previous_hash != previous_hash:
                return False
            body = {
                "sequence": event.sequence,
                "event_type": event.event_type,
                "subject_id": event.subject_id,
                "source_uri": event.source_uri,
                "observed_at": event.observed_at.astimezone(timezone.utc).isoformat(),
                "payload_sha256": event.payload_sha256,
                "metadata": dict(event.metadata),
                "previous_hash": event.previous_hash,
            }
            try:
                actual_hash = _event_hash(body)
            except ProvenanceError:
                return False
            if actual_hash != event.event_hash:
                return False
            previous_hash = event.event_hash
        return True
