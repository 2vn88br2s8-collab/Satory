import pytest

from satory.ingestion.firms import parse_firms_csv
from satory.ingestion.models import SourceFetchError


def test_parse_firms_csv_normalizes_detection_and_marks_uncertainty() -> None:
    payload = (
        b"latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,"
        b"satellite,instrument,confidence,version,bright_t31,frp,daynight\n"
        b"47.1234,32.5678,321.4,0.4,0.3,2026-12-29,1532,"
        b"N,VIIRS,n,2.0NRT,289.2,12.7,D\n"
    )

    items = parse_firms_csv(payload, source="VIIRS_NOAA20_NRT")

    assert len(items) == 1
    item = items[0]
    assert item.published_at.isoformat() == "2026-12-29T15:32:00+00:00"
    assert item.metadata["latitude"] == 47.1234
    assert item.metadata["longitude"] == 32.5678
    assert item.metadata["provider"] == "GeoJSON"
    assert item.metadata["data_provider"] == "NASA FIRMS"
    assert item.metadata["geometry"] == {
        "type": "Point",
        "coordinates": [32.5678, 47.1234],
    }
    assert item.metadata["brightness"] == 321.4
    assert item.metadata["brightness_t31"] == 289.2
    assert item.metadata["frp_mw"] == 12.7
    assert item.metadata["confidence"] == "n"
    assert item.metadata["detection_interpretation"] == (
        "satellite_thermal_anomaly_not_confirmed_fire"
    )


def test_parse_firms_csv_skips_invalid_coordinates_and_time() -> None:
    payload = (
        b"latitude,longitude,acq_date,acq_time,satellite,instrument,confidence,frp\n"
        b"91,20,2026-12-29,1532,N,VIIRS,h,2\n"
        b"47,32,2026-12-29,not-a-time,N,VIIRS,h,2\n"
    )

    assert parse_firms_csv(payload, source="test") == ()


def test_parse_firms_csv_rejects_missing_required_columns() -> None:
    with pytest.raises(SourceFetchError, match="missing required columns"):
        parse_firms_csv(b"latitude,longitude\n1,2\n", source="test")


def test_parse_firms_csv_enforces_row_limit() -> None:
    payload = (
        b"latitude,longitude,acq_date,acq_time,satellite,instrument,confidence,frp\n"
        b"47,32,2026-12-29,1532,N,VIIRS,h,2\n"
        b"48,33,2026-12-29,1533,N,VIIRS,h,3\n"
    )

    with pytest.raises(SourceFetchError, match="row limit"):
        parse_firms_csv(payload, source="test", max_rows=1)
