import csv
import hashlib
import io
from datetime import UTC, datetime, time
from typing import Any

from satory.ingestion.models import FeedItem, SourceFetchError

_REQUIRED_COLUMNS = {
    "latitude",
    "longitude",
    "acq_date",
    "acq_time",
    "satellite",
    "instrument",
    "confidence",
    "frp",
}


def _number(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _acquired_at(row: dict[str, str]) -> datetime | None:
    date_value = row.get("acq_date", "").strip()
    time_value = row.get("acq_time", "").strip()
    if len(time_value) not in {3, 4} or not time_value.isdigit():
        return None
    try:
        parsed_time = time(int(time_value[:-2]), int(time_value[-2:]))
        return datetime.combine(
            datetime.strptime(date_value, "%Y-%m-%d").date(),
            parsed_time,
            tzinfo=UTC,
        )
    except ValueError:
        return None


def parse_firms_csv(
    payload: bytes,
    *,
    source: str,
    max_rows: int = 20_000,
) -> tuple[FeedItem, ...]:
    """Normalize NASA FIRMS CSV detections without implying they are confirmed fires."""
    if max_rows < 1:
        raise ValueError("FIRMS row limit must be positive")
    try:
        text = payload.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        columns = {name.strip().lower() for name in (reader.fieldnames or [])}
        if not _REQUIRED_COLUMNS.issubset(columns):
            missing = sorted(_REQUIRED_COLUMNS - columns)
            raise SourceFetchError(
                "FIRMS CSV is missing required columns: " + ", ".join(missing),
                retryable=False,
            )
        items: list[FeedItem] = []
        for row_number, raw_row in enumerate(reader):
            if row_number >= max_rows:
                raise SourceFetchError(
                    f"FIRMS row limit of {max_rows} exceeded",
                    retryable=False,
                )
            row: dict[str, str] = {
                str(key).strip().lower(): (value or "").strip()
                for key, value in raw_row.items()
                if key is not None
            }
            latitude = _number(row.get("latitude"))
            longitude = _number(row.get("longitude"))
            acquired_at = _acquired_at(row)
            if (
                latitude is None
                or longitude is None
                or not -90 <= latitude <= 90
                or not -180 <= longitude <= 180
                or acquired_at is None
            ):
                continue

            satellite = row.get("satellite", "unknown")
            instrument = row.get("instrument", "unknown")
            external_id = row.get("id") or hashlib.sha256(
                "|".join(
                    (
                        source,
                        satellite,
                        instrument,
                        acquired_at.isoformat(),
                        f"{latitude:.5f}",
                        f"{longitude:.5f}",
                        row.get("confidence", ""),
                        row.get("frp", ""),
                    )
                ).encode()
            ).hexdigest()
            metadata: dict[str, Any] = {
                "provider": "NASA FIRMS",
                "source": source,
                "latitude": latitude,
                "longitude": longitude,
                "satellite": satellite,
                "instrument": instrument,
                "confidence": row.get("confidence"),
                "brightness": _number(row.get("brightness")),
                "brightness_t31": _number(row.get("bright_t31")),
                "frp_mw": _number(row.get("frp")),
                "scan_km": _number(row.get("scan")),
                "track_km": _number(row.get("track")),
                "daynight": row.get("daynight"),
                "acquisition_date": row.get("acq_date"),
                "acquisition_time_utc": row.get("acq_time"),
                "detection_interpretation": "satellite_thermal_anomaly_not_confirmed_fire",
            }
            items.append(
                FeedItem(
                    external_id=external_id,
                    canonical_url="https://firms.modaps.eosdis.nasa.gov/",
                    title=f"NASA FIRMS thermal anomaly — {satellite}/{instrument}",
                    summary=(
                        f"Satellite thermal anomaly at {latitude:.5f}, "
                        f"{longitude:.5f}; confidence={row.get('confidence') or 'unknown'}, "
                        f"FRP={row.get('frp') or 'unknown'} MW."
                    ),
                    published_at=acquired_at,
                    language="en",
                    metadata=metadata,
                )
            )
        return tuple(items)
    except UnicodeDecodeError as exc:
        raise SourceFetchError("FIRMS response is not UTF-8 CSV", retryable=False) from exc
