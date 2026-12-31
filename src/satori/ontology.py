"""Versioned, typed domain ontology primitives for Satori.

The registry validates public-data entities and relationships before they enter
analytical projections. It deliberately contains no person-identification or
biometric matching logic.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from types import MappingProxyType
from typing import Any, Literal, Mapping

ValueType = Literal["string", "integer", "number", "boolean", "date", "datetime"]


class OntologyError(ValueError):
    """An ontology definition or record does not satisfy its contract."""


@dataclass(frozen=True, slots=True)
class PropertySpec:
    name: str
    value_type: ValueType
    required: bool = False
    allowed_values: tuple[str | int | float | bool, ...] = ()

    def __post_init__(self) -> None:
        if not self.name or self.name.strip() != self.name:
            raise OntologyError("Property names must be non-empty and trimmed")
        if self.value_type not in {
            "string", "integer", "number", "boolean", "date", "datetime"
        }:
            raise OntologyError("Unsupported ontology property type")
        if len(set(self.allowed_values)) != len(self.allowed_values):
            raise OntologyError("Allowed property values must be unique")


@dataclass(frozen=True, slots=True)
class EntityType:
    name: str
    properties: tuple[PropertySpec, ...] = ()

    def __post_init__(self) -> None:
        if not self.name or self.name.strip() != self.name:
            raise OntologyError("Entity type names must be non-empty and trimmed")
        names = [item.name for item in self.properties]
        if len(names) != len(set(names)):
            raise OntologyError("Entity property names must be unique")


@dataclass(frozen=True, slots=True)
class RelationshipType:
    name: str
    source_types: tuple[str, ...]
    target_types: tuple[str, ...]
    directed: bool = True

    def __post_init__(self) -> None:
        if not self.name or not self.source_types or not self.target_types:
            raise OntologyError("Relationship names and endpoint types are required")
        if len(set(self.source_types)) != len(self.source_types):
            raise OntologyError("Relationship source types must be unique")
        if len(set(self.target_types)) != len(self.target_types):
            raise OntologyError("Relationship target types must be unique")


@dataclass(frozen=True, slots=True)
class OntologyDefinition:
    name: str
    version: str
    entity_types: tuple[EntityType, ...]
    relationship_types: tuple[RelationshipType, ...]

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise OntologyError("Ontology name and version are required")
        entity_names = [item.name for item in self.entity_types]
        relationship_names = [item.name for item in self.relationship_types]
        if len(entity_names) != len(set(entity_names)):
            raise OntologyError("Entity type names must be unique")
        if len(relationship_names) != len(set(relationship_names)):
            raise OntologyError("Relationship type names must be unique")
        known = set(entity_names)
        for relation in self.relationship_types:
            if not set(relation.source_types + relation.target_types) <= known:
                raise OntologyError("Relationship references an unknown entity type")


@dataclass(frozen=True, slots=True)
class EntityRecord:
    entity_id: str
    ontology_name: str
    ontology_version: str
    entity_type: str
    attributes: Mapping[str, Any]
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    def __post_init__(self) -> None:
        if not self.entity_id:
            raise OntologyError("Entity ID is required")
        if self.valid_from and self.valid_from.tzinfo is None:
            raise OntologyError("Entity valid-from timestamp must include a timezone")
        if self.valid_to and self.valid_to.tzinfo is None:
            raise OntologyError("Entity valid-to timestamp must include a timezone")
        if self.valid_from and self.valid_to and self.valid_from >= self.valid_to:
            raise OntologyError("Entity validity interval must be increasing")
        object.__setattr__(self, "attributes", MappingProxyType(dict(self.attributes)))


@dataclass(frozen=True, slots=True)
class RelationshipRecord:
    relationship_id: str
    ontology_name: str
    ontology_version: str
    relationship_type: str
    source_entity_id: str
    source_entity_type: str
    target_entity_id: str
    target_entity_type: str
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    def __post_init__(self) -> None:
        if not all((self.relationship_id, self.source_entity_id, self.target_entity_id)):
            raise OntologyError("Relationship and endpoint IDs are required")
        if self.source_entity_id == self.target_entity_id:
            raise OntologyError("Self-relationships require an explicit domain definition")
        if self.valid_from and self.valid_to and self.valid_from >= self.valid_to:
            raise OntologyError("Relationship validity interval must be increasing")


class OntologyRegistry:
    """Immutable-by-version ontology registry with strict record validation."""

    def __init__(self) -> None:
        self._definitions: dict[tuple[str, str], OntologyDefinition] = {}

    def register(self, definition: OntologyDefinition) -> None:
        key = (definition.name, definition.version)
        if key in self._definitions:
            if self._definitions[key] != definition:
                raise OntologyError("An ontology version cannot be overwritten")
            return
        self._definitions[key] = definition

    def get(self, name: str, version: str) -> OntologyDefinition:
        try:
            return self._definitions[(name, version)]
        except KeyError as exc:
            raise OntologyError("Ontology version was not found") from exc

    def validate_entity(self, record: EntityRecord) -> None:
        definition = self.get(record.ontology_name, record.ontology_version)
        entity_type = next(
            (item for item in definition.entity_types if item.name == record.entity_type),
            None,
        )
        if entity_type is None:
            raise OntologyError("Entity type is not part of this ontology version")
        specs = {item.name: item for item in entity_type.properties}
        unknown = set(record.attributes) - set(specs)
        if unknown:
            raise OntologyError(f"Unknown entity properties: {', '.join(sorted(unknown))}")
        for name, spec in specs.items():
            if name not in record.attributes:
                if spec.required:
                    raise OntologyError(f"Required entity property is missing: {name}")
                continue
            value = record.attributes[name]
            if not self._matches_type(value, spec.value_type):
                raise OntologyError(f"Entity property has invalid type: {name}")
            if spec.allowed_values and value not in spec.allowed_values:
                raise OntologyError(f"Entity property is outside its allowed values: {name}")

    def validate_relationship(
        self, record: RelationshipRecord, source: EntityRecord, target: EntityRecord
    ) -> None:
        definition = self.get(record.ontology_name, record.ontology_version)
        relation = next(
            (item for item in definition.relationship_types
             if item.name == record.relationship_type),
            None,
        )
        if relation is None:
            raise OntologyError("Relationship type is not part of this ontology version")
        if (record.source_entity_id, record.target_entity_id) != (
            source.entity_id, target.entity_id
        ):
            raise OntologyError("Relationship endpoint IDs do not match supplied entities")
        if (record.source_entity_type, record.target_entity_type) != (
            source.entity_type, target.entity_type
        ):
            raise OntologyError("Relationship endpoint types do not match supplied entities")
        if source.entity_type not in relation.source_types:
            raise OntologyError("Source entity type is not allowed for this relationship")
        if target.entity_type not in relation.target_types:
            raise OntologyError("Target entity type is not allowed for this relationship")
        if source.ontology_name != record.ontology_name or target.ontology_name != record.ontology_name:
            raise OntologyError("Relationship endpoints must use the same ontology")
        if source.ontology_version != record.ontology_version or target.ontology_version != record.ontology_version:
            raise OntologyError("Relationship endpoints must use the same ontology version")

    @staticmethod
    def _matches_type(value: Any, value_type: ValueType) -> bool:
        if value_type == "string":
            return isinstance(value, str)
        if value_type == "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        if value_type == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if value_type == "boolean":
            return isinstance(value, bool)
        if value_type == "date":
            return isinstance(value, date) and not isinstance(value, datetime)
        if value_type == "datetime":
            return isinstance(value, datetime) and value.tzinfo is not None
        return False
