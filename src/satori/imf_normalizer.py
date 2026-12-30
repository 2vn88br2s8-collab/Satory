"""Normalize IMF SDMX-JSON data messages without losing dimension or attribute levels."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from satory.ingestion.models import SourceFetchError


@dataclass(frozen=True, slots=True)
class IMFObservation:
    measure_code: str
    value: Decimal | None
    period: str | None
    dimensions: dict[str, str]
    attributes: dict[str, Any]
    dataset_attributes: dict[str, Any]
    series_attributes: dict[str, Any]
    observation_attributes: dict[str, Any]
    dimension_group_attributes: dict[str, Any]
    dimension_group_annotations: tuple[dict[str, Any], ...]
    dimension_group_attributes_raw: dict[str, Any]
    structure_annotations: tuple[dict[str, Any], ...]
    component_annotations: dict[str, tuple[dict[str, Any], ...]]
    component_value_annotations: dict[str, dict[str, tuple[dict[str, Any], ...]]]
    dataset_annotations: tuple[dict[str, Any], ...]
    series_annotations: tuple[dict[str, Any], ...]
    observation_annotations: tuple[dict[str, Any], ...]
    dataset_index: int
    series_key: str | None
    observation_key: str


def _decode_annotations(
    raw_indexes: Any, annotations: list[dict[str, Any]]
) -> tuple[dict[str, Any], ...]:
    if raw_indexes is None:
        return ()
    if not isinstance(raw_indexes, list):
        raise SourceFetchError("SDMX annotation references must be an array")
    decoded = []
    for raw_index in raw_indexes:
        if (
            not isinstance(raw_index, int)
            or isinstance(raw_index, bool)
            or raw_index < 0
            or raw_index >= len(annotations)
        ):
            raise SourceFetchError("SDMX annotation index is out of range")
        decoded.append(dict(annotations[raw_index]))
    return tuple(decoded)


def _annotation_metadata(
    structure: dict[str, Any],
    annotation_table: list[dict[str, Any]],
) -> tuple[
    tuple[dict[str, Any], ...],
    dict[str, tuple[dict[str, Any], ...]],
    dict[str, dict[str, tuple[dict[str, Any], ...]]],
]:
    # SDMX stores the annotation lookup table on each structure object.
    # Component/data-set/series/observation fields carry indexes into this table.
    structure_annotations = tuple(dict(item) for item in annotation_table)
    component_annotations: dict[str, tuple[dict[str, Any], ...]] = {}
    value_annotations: dict[str, dict[str, tuple[dict[str, Any], ...]]] = {}
    for kind in ("dimensions", "attributes", "measures"):
        group = structure.get(kind, {})
        if not isinstance(group, dict):
            raise SourceFetchError(f"Invalid SDMX {kind} structure")
        for level in ("dataSet", "dimensionGroup", "series", "observation"):
            for component in _component_list(group, level):
                identifier = _component_id(component)
                refs = _decode_annotations(component.get("annotations"), annotation_table)
                if refs:
                    component_annotations[identifier] = refs
                values = component.get("values", [])
                if values is None:
                    continue
                if not isinstance(values, list):
                    raise SourceFetchError("SDMX component values must be an array")
                indexed: dict[str, tuple[dict[str, Any], ...]] = {}
                for index, value in enumerate(values):
                    if not isinstance(value, dict):
                        raise SourceFetchError("SDMX component value entry must be an object")
                    refs = _decode_annotations(value.get("annotations"), annotation_table)
                    if refs:
                        indexed[str(index)] = refs
                if indexed:
                    value_annotations[identifier] = indexed
    return structure_annotations, component_annotations, value_annotations


def _component_list(parent: dict[str, Any], level: str) -> list[dict[str, Any]]:
    raw = parent.get(level, [])
    if raw is None:
        return []
    if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
        raise SourceFetchError(f"Invalid SDMX component list at {level} level")
    return raw


def _components(container: dict[str, Any], kind: str, level: str) -> list[dict[str, Any]]:
    group = container.get(kind, {})
    if not isinstance(group, dict):
        raise SourceFetchError(f"Invalid SDMX {kind} structure")
    return _component_list(group, level)


def _component_id(component: dict[str, Any]) -> str:
    identifier = component.get("id")
    if not isinstance(identifier, str) or not identifier:
        raise SourceFetchError("SDMX component has no identifier")
    return identifier


def _decode_value(component: dict[str, Any], raw: Any) -> Any:
    values = component.get("values")
    if values is None:
        return raw
    if not isinstance(values, list):
        raise SourceFetchError("SDMX component values must be an array")
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0 or raw >= len(values):
        raise SourceFetchError("SDMX component value index is out of range")
    item = values[raw]
    if not isinstance(item, dict):
        raise SourceFetchError("SDMX component value entry must be an object")
    if "id" in item:
        return item["id"]
    if "value" in item:
        return item["value"]
    raise SourceFetchError("SDMX component value has neither id nor value")


def _decode_level_values(
    components: list[dict[str, Any]],
    indexes: list[str],
) -> tuple[dict[str, str], dict[str, int]]:
    if len(indexes) != len(components):
        raise SourceFetchError("SDMX dimension key does not match its component count")
    result: dict[str, str] = {}
    index_map: dict[str, int] = {}
    for component, raw_index in zip(components, indexes, strict=True):
        if not raw_index.isascii() or not raw_index.isdecimal():
            raise SourceFetchError("SDMX dimension index is not a non-negative integer")
        index = int(raw_index)
        value = _decode_value(component, index)
        if not isinstance(value, (str, int, float, bool)):
            raise SourceFetchError("SDMX dimension value is not scalar")
        identifier = _component_id(component)
        result[identifier] = str(value)
        index_map[identifier] = index
    return result, index_map


def _decode_attributes(
    components: list[dict[str, Any]],
    raw_values: Any,
) -> dict[str, Any]:
    if not components:
        return {}
    if raw_values is None:
        raw_values = []
    if not isinstance(raw_values, list):
        raise SourceFetchError("SDMX attributes must be an array")
    decoded: dict[str, Any] = {}
    for index, component in enumerate(components):
        if index < len(raw_values):
            raw = raw_values[index]
            if raw is None:
                continue
            value = _decode_value(component, raw)
        else:
            value = component.get("default")
            if value is None:
                continue
        decoded[_component_id(component)] = value
    return decoded


def _ordered_dimensions(structure: dict[str, Any], level: str) -> list[dict[str, Any]]:
    components = _components(structure, "dimensions", level)
    positions = [item.get("keyPosition") for item in components]
    if any(
        not isinstance(position, int)
        or isinstance(position, bool)
        or position < 0
        for position in positions
    ):
        raise SourceFetchError(f"SDMX {level} dimensions require non-negative keyPosition values")
    if len(set(positions)) != len(positions):
        raise SourceFetchError(f"SDMX {level} dimension positions are duplicated")
    return sorted(components, key=lambda item: item["keyPosition"])


def _dataset_dimensions(
    structure: dict[str, Any],
) -> tuple[dict[str, str], dict[str, int]]:
    components = _components(structure, "dimensions", "dataSet")
    result: dict[str, str] = {}
    index_map: dict[str, int] = {}
    for component in components:
        position = component.get("keyPosition")
        if not isinstance(position, int) or isinstance(position, bool) or position < 0:
            raise SourceFetchError(
                "SDMX dataset dimensions require non-negative keyPosition values"
            )
        values = component.get("values")
        if not isinstance(values, list) or len(values) != 1:
            raise SourceFetchError("Dataset-level SDMX dimensions must have one value")
        identifier = _component_id(component)
        result[identifier] = str(_decode_value(component, 0))
        index_map[identifier] = 0
    return result, index_map


def _dimension_group_values(
    raw_groups: dict[str, Any],
    components: list[dict[str, Any]],
    dimensions: list[dict[str, Any]],
    indexes: dict[str, int],
    annotation_table: list[dict[str, Any]],
) -> tuple[dict[str, Any], tuple[dict[str, Any], ...]]:
    resolved: dict[str, Any] = {}
    annotations: list[dict[str, Any]] = []
    for group_key, raw_values in raw_groups.items():
        if not isinstance(group_key, str):
            raise SourceFetchError("SDMX dimension-group key must be a string")
        key_parts = group_key.split(":")
        if len(key_parts) != len(dimensions) or any(
            part and (not part.isascii() or not part.isdecimal())
            for part in key_parts
        ):
            raise SourceFetchError("SDMX dimension-group key has an invalid shape")
        matches = all(
            not part or indexes.get(_component_id(dimension)) == int(part)
            for dimension, part in zip(dimensions, key_parts, strict=True)
            if part
        )
        if not matches:
            continue
        if not isinstance(raw_values, list):
            raise SourceFetchError("SDMX dimension-group attributes must be an array")
        attribute_values = raw_values[: len(components)]
        annotation_indexes = raw_values[len(components) :]
        values = _decode_attributes(components, attribute_values)
        group_annotations = _decode_annotations(annotation_indexes, annotation_table)
        for identifier, value in values.items():
            if identifier in resolved and resolved[identifier] != value:
                raise SourceFetchError("Conflicting SDMX dimension-group attribute values")
            resolved[identifier] = value
        for annotation in group_annotations:
            if annotation not in annotations:
                annotations.append(annotation)
    return resolved, tuple(annotations)


def _measure_components(structure: dict[str, Any]) -> list[dict[str, Any]]:
    if "measures" in structure:
        components = _components(structure, "measures", "observation")
        if not components:
            raise SourceFetchError("IMF SDMX structure contains no observation measures")
        return components
    return [{"id": "OBS_VALUE"}]


def _measure_value(component: dict[str, Any], raw: Any) -> Decimal | None:
    if raw is None:
        return None
    value = _decode_value(component, raw)
    if isinstance(value, bool) or isinstance(value, (dict, list)):
        raise SourceFetchError("SDMX observation measure must be numeric or null")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise SourceFetchError("SDMX observation measure is not numeric") from exc
    if not parsed.is_finite():
        raise SourceFetchError("SDMX observation measure must be finite")
    return parsed


def normalize_imf_data_message(message: dict[str, Any]) -> tuple[IMFObservation, ...]:
    """Decode series and flat observations using structure-provided indexes."""
    data = message.get("data")
    if not isinstance(data, dict):
        raise SourceFetchError("IMF SDMX message has no data object")
    structures = data.get("structures")
    datasets = data.get("dataSets")
    if not isinstance(structures, list) or not isinstance(datasets, list):
        raise SourceFetchError("IMF SDMX message has no structures or data sets")

    normalized: list[IMFObservation] = []
    for dataset_index, dataset in enumerate(datasets):
        if not isinstance(dataset, dict):
            raise SourceFetchError("IMF SDMX data set must be an object")
        structure_index = dataset.get("structure", 0)
        if (
            not isinstance(structure_index, int)
            or isinstance(structure_index, bool)
            or structure_index < 0
            or structure_index >= len(structures)
        ):
            raise SourceFetchError("IMF SDMX data set references an unknown structure")
        structure = structures[structure_index]
        if not isinstance(structure, dict):
            raise SourceFetchError("IMF SDMX structure must be an object")
        annotation_table = structure.get("annotations", [])
        if annotation_table is None:
            annotation_table = []
        if not isinstance(annotation_table, list) or any(
            not isinstance(item, dict) for item in annotation_table
        ):
            raise SourceFetchError("IMF SDMX structure annotations must be an array of objects")

        (
            structure_annotations,
            component_annotations,
            component_value_annotations,
        ) = _annotation_metadata(structure, annotation_table)
        dataset_dims, dataset_indexes = _dataset_dimensions(structure)
        dataset_dim_defs = _components(structure, "dimensions", "dataSet")
        series_dims = _ordered_dimensions(structure, "series")
        observation_dims = _ordered_dimensions(structure, "observation")
        all_dimensions = dataset_dim_defs + series_dims + observation_dims
        ordered_dimensions = sorted(
            all_dimensions, key=lambda dimension: dimension["keyPosition"]
        )
        all_positions = [item["keyPosition"] for item in all_dimensions]
        all_ids = [_component_id(item) for item in all_dimensions]
        if len(set(all_positions)) != len(all_positions):
            raise SourceFetchError("SDMX dimension key positions are duplicated")
        if len(set(all_ids)) != len(all_ids):
            raise SourceFetchError("SDMX dimension identifiers are duplicated")
        dataset_attr_defs = _components(structure, "attributes", "dataSet")
        series_attr_defs = _components(structure, "attributes", "series")
        observation_attr_defs = _components(structure, "attributes", "observation")
        dimension_group_attr_defs = _components(structure, "attributes", "dimensionGroup")
        measure_defs = _measure_components(structure)
        dataset_attrs = _decode_attributes(dataset_attr_defs, dataset.get("attributes"))
        dataset_annotations = _decode_annotations(
            dataset.get("annotations"), annotation_table
        )
        group_attrs_raw = dataset.get("dimensionGroupAttributes", {})
        if group_attrs_raw is None:
            group_attrs_raw = {}
        if not isinstance(group_attrs_raw, dict):
            raise SourceFetchError("SDMX dimensionGroupAttributes must be an object")

        def append_observations(
            observation_map: Any,
            *,
            series_key: str | None,
            base_dimensions: dict[str, str],
            base_dimension_indexes: dict[str, int],
            series_attrs: dict[str, Any],
            current_series_annotations: tuple[dict[str, Any], ...] = (),
            observation_dims: list[dict[str, Any]] = observation_dims,
            dataset_dims: dict[str, str] = dataset_dims,
            dataset_indexes: dict[str, int] = dataset_indexes,
            group_attrs_raw: dict[str, Any] = group_attrs_raw,
            dimension_group_attr_defs: list[dict[str, Any]] = dimension_group_attr_defs,
            ordered_dimensions: list[dict[str, Any]] = ordered_dimensions,
            measure_defs: list[dict[str, Any]] = measure_defs,
            observation_attr_defs: list[dict[str, Any]] = observation_attr_defs,
            annotation_table: list[dict[str, Any]] = annotation_table,
            dataset_attrs: dict[str, Any] = dataset_attrs,
            structure_annotations: tuple[dict[str, Any], ...] = structure_annotations,
            component_annotations: dict[str, tuple[dict[str, Any], ...]] = component_annotations,
            component_value_annotations: dict[
                str, dict[str, tuple[dict[str, Any], ...]]
            ] = component_value_annotations,
            dataset_annotations: tuple[dict[str, Any], ...] = dataset_annotations,
            dataset_index: int = dataset_index,
        ) -> None:
            if not isinstance(observation_map, dict):
                raise SourceFetchError("SDMX observations must be an object")
            for observation_key, values in observation_map.items():
                if not isinstance(observation_key, str):
                    raise SourceFetchError("SDMX observation key must be a string")
                indexes = observation_key.split(":") if observation_key else []
                observation_values, observation_indexes = _decode_level_values(
                    observation_dims, indexes
                )
                dimensions = {**dataset_dims, **base_dimensions, **observation_values}
                dimension_indexes = {
                    **dataset_indexes,
                    **base_dimension_indexes,
                    **observation_indexes,
                }
                group_attrs, group_annotations = _dimension_group_values(
                    group_attrs_raw,
                    dimension_group_attr_defs,
                    ordered_dimensions,
                    dimension_indexes,
                    annotation_table,
                )
                if not isinstance(values, list):
                    raise SourceFetchError("SDMX observation values must be an array")
                if len(values) < len(measure_defs):
                    raise SourceFetchError("SDMX observation omits a required measure slot")
                measure_values = values[: len(measure_defs)]
                attribute_slots = values[len(measure_defs) :]
                observation_attrs = _decode_attributes(
                    observation_attr_defs,
                    attribute_slots[: len(observation_attr_defs)],
                )
                observation_annotations = _decode_annotations(
                    attribute_slots[len(observation_attr_defs) :], annotation_table
                )
                for measure, raw_value in zip(measure_defs, measure_values, strict=True):
                    measure_code = _component_id(measure)
                    value = _measure_value(measure, raw_value)
                    combined_attrs = {
                        **dataset_attrs,
                        **group_attrs,
                        **series_attrs,
                        **observation_attrs,
                    }
                    normalized.append(
                        IMFObservation(
                            measure_code=measure_code,
                            value=value,
                            period=dimensions.get("TIME_PERIOD"),
                            dimensions=dimensions,
                            attributes=combined_attrs,
                            dataset_attributes=dataset_attrs,
                            series_attributes=series_attrs,
                            observation_attributes=observation_attrs,
                            dimension_group_attributes=group_attrs,
                            dimension_group_annotations=group_annotations,
                            dimension_group_attributes_raw=group_attrs_raw,
                            structure_annotations=structure_annotations,
                            component_annotations=component_annotations,
                            component_value_annotations=component_value_annotations,
                            dataset_annotations=dataset_annotations,
                            series_annotations=current_series_annotations,
                            observation_annotations=observation_annotations,
                            dataset_index=dataset_index,
                            series_key=series_key,
                            observation_key=observation_key,
                        )
                    )

        series_map = dataset.get("series")
        if series_map is not None:
            if not isinstance(series_map, dict):
                raise SourceFetchError("SDMX series must be an object")
            for series_key, series in series_map.items():
                if not isinstance(series_key, str) or not isinstance(series, dict):
                    raise SourceFetchError("SDMX series entry has an invalid shape")
                series_indexes = series_key.split(":") if series_key else []
                series_values, series_indexes_map = _decode_level_values(
                    series_dims, series_indexes
                )
                series_attrs = _decode_attributes(series_attr_defs, series.get("attributes"))
                series_annotations = _decode_annotations(
                    series.get("annotations"), annotation_table
                )
                append_observations(
                    series.get("observations", {}),
                    series_key=series_key,
                    base_dimensions=series_values,
                    base_dimension_indexes=series_indexes_map,
                    series_attrs=series_attrs,
                    current_series_annotations=series_annotations,
                )
        elif "observations" in dataset:
            append_observations(
                dataset.get("observations"),
                series_key=None,
                base_dimensions={},
                base_dimension_indexes={},
                series_attrs={},
                current_series_annotations=(),
            )
        else:
            raise SourceFetchError("IMF SDMX data set contains no observations")

    return tuple(normalized)
