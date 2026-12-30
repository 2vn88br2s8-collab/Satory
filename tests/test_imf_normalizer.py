from decimal import Decimal

import pytest

from satory.imf_normalizer import normalize_imf_data_message
from satory.ingestion.models import SourceFetchError


def _component(identifier, values, *, position=None):
    result = {"id": identifier, "values": [{"id": value} for value in values]}
    if position is not None:
        result["keyPosition"] = position
    return result


def test_normalizes_series_dimensions_and_all_attribute_levels():
    message = {
        "data": {
            "structures": [{
                "dimensions": {
                    "dataSet": [_component("INDICATOR", ["CPI"], position=0)],
                    "series": [_component("COUNTRY", ["USA"], position=1)],
                    "observation": [
                        _component("TIME_PERIOD", ["2024-M01", "2024-M02"], position=2)
                    ],
                },
                "measures": {"observation": [{"id": "OBS_VALUE"}]},
                "attributes": {
                    "dataSet": [{"id": "UNIT", "values": [{"id": "INDEX"}]}],
                    "dimensionGroup": [
                        {
                            "id": "GEO_SCOPE",
                            "relationship": {"dimensions": ["INDICATOR"]},
                        }
                    ],
                    "series": [
                        {"id": "FREQUENCY", "values": [{"id": "M"}]},
                        {
                            "id": "SOURCE",
                            "default": "IMF",
                            "values": [{"id": "IMF"}],
                        },
                    ],
                    "observation": [{"id": "STATUS", "values": [{"id": "P"}]}],
                },
            }],
            "dataSets": [{
                "attributes": [0],
                "dimensionGroupAttributes": {"0::": ["GLOBAL"]},
                "series": {
                    "0": {
                        "attributes": [0],
                        "observations": {"0": [101.2, 0], "1": [None, 0]},
                    }
                },
            }],
        }
    }

    observations = normalize_imf_data_message(message)

    assert len(observations) == 2
    assert observations[0].value == Decimal("101.2")
    assert observations[0].period == "2024-M01"
    assert observations[0].dimensions == {
        "INDICATOR": "CPI", "COUNTRY": "USA", "TIME_PERIOD": "2024-M01"
    }
    assert observations[0].attributes == {
        "UNIT": "INDEX",
        "GEO_SCOPE": "GLOBAL",
        "FREQUENCY": "M",
        "SOURCE": "IMF",
        "STATUS": "P",
    }
    assert observations[1].value is None
    assert observations[1].period == "2024-M02"
    assert observations[0].dimension_group_attributes == {"GEO_SCOPE": "GLOBAL"}
    assert observations[0].dimension_group_attributes_raw == {"0::": ["GLOBAL"]}


def test_normalizes_flat_observation_keys_and_multiple_measures():
    message = {
        "data": {
            "structures": [{
                "dimensions": {
                    "dataSet": [],
                    "series": [],
                    "observation": [
                        _component("COUNTRY", ["USA", "CAN"], position=0),
                        _component("TIME_PERIOD", ["2023", "2024"], position=1),
                    ],
                },
                "measures": {"observation": [
                    {"id": "OBS_VALUE"}, {"id": "OBS_UPPER"}
                ]},
                "attributes": {"observation": []},
            }],
            "dataSets": [{
                "observations": {
                    "0:0": [1.5, 2.5],
                    "1:1": [3.5, None],
                }
            }],
        }
    }

    observations = normalize_imf_data_message(message)

    assert [item.measure_code for item in observations] == [
        "OBS_VALUE", "OBS_UPPER", "OBS_VALUE", "OBS_UPPER"
    ]
    assert observations[0].dimensions == {"COUNTRY": "USA", "TIME_PERIOD": "2023"}
    assert observations[1].value == Decimal("2.5")
    assert observations[3].value is None


def test_rejects_out_of_range_dimension_index_and_invalid_structure_reference():
    message = {
        "data": {
            "structures": [{
                "dimensions": {
                    "dataSet": [],
                    "series": [],
                    "observation": [_component("TIME_PERIOD", ["2024"], position=0)],
                },
                "measures": {"observation": [{"id": "OBS_VALUE"}]},
            }],
            "dataSets": [{"observations": {"4": [1]}}],
        }
    }

    with pytest.raises(SourceFetchError, match="out of range"):
        normalize_imf_data_message(message)

    message["data"]["dataSets"][0]["structure"] = 3
    with pytest.raises(SourceFetchError, match="unknown structure"):
        normalize_imf_data_message(message)


def test_rejects_dimension_key_length_mismatch_and_non_numeric_measure():
    message = {
        "data": {
            "structures": [{
                "dimensions": {
                    "dataSet": [],
                    "series": [],
                    "observation": [_component("TIME_PERIOD", ["2024"], position=0)],
                },
                "measures": {"observation": [{"id": "OBS_VALUE"}]},
            }],
            "dataSets": [{"observations": {"": ["not-a-number"]}}],
        }
    }
    with pytest.raises(SourceFetchError, match="dimension key"):
        normalize_imf_data_message(message)


def test_rejects_explicit_empty_measure_structure():
    message = {
        "data": {
            "structures": [{
                "dimensions": {
                    "dataSet": [],
                    "series": [],
                    "observation": [_component("TIME_PERIOD", ["2024"], position=0)],
                },
                "measures": {"observation": []},
            }],
            "dataSets": [{"observations": {"0": [1]}}],
        }
    }
    with pytest.raises(SourceFetchError, match="no observation measures"):
        normalize_imf_data_message(message)



def test_resolves_annotations_at_structure_component_value_dataset_series_and_observation_levels():
    annotations = [
        {"id": "a0", "title": "Structure note"},
        {"id": "a1", "title": "Dimension note"},
        {"id": "a2", "title": "Country code note"},
        {"id": "a3", "title": "Measure note"},
        {"id": "a4", "title": "Dataset note"},
        {"id": "a5", "title": "Series note"},
        {"id": "a6", "title": "Observation note"},
    ]
    time = _component("TIME_PERIOD", ["2024-M01"], position=1)
    time["values"][0]["annotations"] = [2]
    time["annotations"] = [1]
    measure = {"id": "OBS_VALUE", "annotations": [3]}
    message = {
        "data": {
            "structures": [{
                "annotations": annotations,
                "dimensions": {
                    "dataSet": [],
                    "series": [_component("COUNTRY", ["USA"], position=0)],
                    "observation": [time],
                },
                "measures": {"observation": [measure]},
                "attributes": {"observation": [
                    {"id": "OBS_STATUS", "values": [{"id": "P"}]},
                    {"id": "NOTE", "values": [{"id": "N"}]},
                ]},
            }],
            "dataSets": [{
                "annotations": [4],
                "series": {
                    "0": {
                        "annotations": [5],
                        "observations": {"0": [12.5, 0, None, 6]},
                    }
                },
            }],
        }
    }

    observation = normalize_imf_data_message(message)[0]

    assert observation.structure_annotations == tuple(annotations)
    assert observation.component_annotations == {
        "TIME_PERIOD": (annotations[1],),
        "OBS_VALUE": (annotations[3],),
    }
    assert observation.component_value_annotations == {
        "TIME_PERIOD": {"0": (annotations[2],)}
    }
    assert observation.dataset_annotations == (annotations[4],)
    assert observation.series_annotations == (annotations[5],)
    assert observation.observation_annotations == (annotations[6],)



def test_resolves_dimension_group_annotations_after_attribute_values():
    message = {
        "data": {
            "structures": [{
                "annotations": [{"id": "group-note", "title": "Group note"}],
                "dimensions": {
                    "dataSet": [],
                    "series": [],
                    "observation": [
                        _component("COUNTRY", ["USA"], position=0),
                        _component("TIME_PERIOD", ["2024"], position=1),
                    ],
                },
                "measures": {"observation": [{"id": "OBS_VALUE"}]},
                "attributes": {
                    "dimensionGroup": [{"id": "GEO_SCOPE"}],
                    "observation": [],
                },
            }],
            "dataSets": [{
                "dimensionGroupAttributes": {"0:": ["GLOBAL", 0]},
                "observations": {"0:0": [1.0]},
            }],
        }
    }

    observation = normalize_imf_data_message(message)[0]

    assert observation.dimension_group_attributes == {"GEO_SCOPE": "GLOBAL"}
    assert observation.dimension_group_annotations == (
        {"id": "group-note", "title": "Group note"},
    )

    message["data"]["structures"][0]["attributes"]["dimensionGroup"] = []
    message["data"]["dataSets"][0]["dimensionGroupAttributes"] = {"0:": [0]}
    annotation_only = normalize_imf_data_message(message)[0]
    assert annotation_only.dimension_group_attributes == {}
    assert annotation_only.dimension_group_annotations == (
        {"id": "group-note", "title": "Group note"},
    )



def test_rejects_out_of_range_annotation_reference():
    message = {
        "data": {
            "structures": [{
                "annotations": [{"id": "only"}],
                "dimensions": {"dataSet": [], "series": [], "observation": [
                    _component("TIME_PERIOD", ["2024"], position=0)
                ]},
                "measures": {"observation": [{"id": "OBS_VALUE"}]},
            }],
            "dataSets": [{
                "annotations": [1],
                "observations": {"0": [1]},
            }],
        }
    }

    with pytest.raises(SourceFetchError, match="annotation index is out of range"):
        normalize_imf_data_message(message)
