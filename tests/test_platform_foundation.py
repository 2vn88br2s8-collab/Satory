from datetime import datetime, timezone

import pytest

from satori.ontology import (
    EntityRecord,
    EntityType,
    OntologyDefinition,
    OntologyError,
    OntologyRegistry,
    PropertySpec,
    RelationshipRecord,
    RelationshipType,
)
from satori.provenance import ProvenanceChain, ProvenanceError, payload_digest


def _registry() -> OntologyRegistry:
    registry = OntologyRegistry()
    registry.register(
        OntologyDefinition(
            name="public-data",
            version="1.0.0",
            entity_types=(
                EntityType(
                    "organization",
                    (
                        PropertySpec("name", "string", required=True),
                        PropertySpec("country", "string", allowed_values=("UA", "PL")),
                        PropertySpec("population", "integer"),
                    ),
                ),
                EntityType("event"),
            ),
            relationship_types=(
                RelationshipType("reported-by", ("event",), ("organization",)),
            ),
        )
    )
    return registry


def test_ontology_validates_required_and_typed_properties() -> None:
    registry = _registry()
    valid = EntityRecord(
        "org-1", "public-data", "1.0.0", "organization",
        {"name": "Example", "country": "UA", "population": 12},
    )
    registry.validate_entity(valid)

    with pytest.raises(OntologyError, match="Required"):
        registry.validate_entity(
            EntityRecord("org-2", "public-data", "1.0.0", "organization", {})
        )
    with pytest.raises(OntologyError, match="invalid type"):
        registry.validate_entity(
            EntityRecord(
                "org-3", "public-data", "1.0.0", "organization",
                {"name": "Example", "population": True},
            )
        )


def test_ontology_rejects_unknown_properties_and_enum_values() -> None:
    registry = _registry()
    with pytest.raises(OntologyError, match="Unknown"):
        registry.validate_entity(
            EntityRecord("org-1", "public-data", "1.0.0", "organization",
                         {"name": "Example", "secret": "x"})
        )
    with pytest.raises(OntologyError, match="allowed values"):
        registry.validate_entity(
            EntityRecord("org-1", "public-data", "1.0.0", "organization",
                         {"name": "Example", "country": "XX"})
        )


def test_ontology_versions_cannot_be_overwritten() -> None:
    registry = _registry()
    with pytest.raises(OntologyError, match="cannot be overwritten"):
        registry.register(
            OntologyDefinition("public-data", "1.0.0", (EntityType("other"),), ())
        )


def test_relationship_endpoints_are_type_checked() -> None:
    registry = _registry()
    event = EntityRecord("event-1", "public-data", "1.0.0", "event", {})
    org = EntityRecord(
        "org-1", "public-data", "1.0.0", "organization", {"name": "Example"}
    )
    relation = RelationshipRecord(
        "rel-1", "public-data", "1.0.0", "reported-by",
        "event-1", "event", "org-1", "organization",
    )
    registry.validate_relationship(relation, event, org)
    with pytest.raises(OntologyError, match="Source entity type"):
        registry.validate_relationship(relation, org, event)


def test_provenance_chain_verifies_and_links_events() -> None:
    chain = ProvenanceChain()
    first = chain.append(
        event_type="ingested", subject_id="document-1",
        source_uri="https://data.example.org/feed",
        payload_sha256=payload_digest(b"first"),
        observed_at=datetime(2026, 12, 31, tzinfo=timezone.utc),
    )
    second = chain.append(
        event_type="normalized", subject_id="document-1",
        source_uri="https://data.example.org/feed",
        payload_sha256=payload_digest(b"normalized"),
    )
    assert first.sequence == 1
    assert second.previous_hash == first.event_hash
    assert chain.verify()


def test_provenance_rejects_unsafe_source_and_naive_time() -> None:
    chain = ProvenanceChain()
    with pytest.raises(ProvenanceError):
        chain.append(
            event_type="ingested", subject_id="doc",
            source_uri="http://data.example.org",
            payload_sha256=payload_digest(b"x"),
        )
    with pytest.raises(ProvenanceError):
        chain.append(
            event_type="ingested", subject_id="doc",
            source_uri="https://data.example.org",
            payload_sha256=payload_digest(b"x"),
            observed_at=datetime(2026, 12, 31),
        )


def test_provenance_detects_event_tampering() -> None:
    chain = ProvenanceChain()
    event = chain.append(
        event_type="ingested", subject_id="doc",
        source_uri="https://data.example.org",
        payload_sha256=payload_digest(b"x"),
    )
    object.__setattr__(event, "subject_id", "tampered")
    assert not chain.verify()
