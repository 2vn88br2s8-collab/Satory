import re
import xml.etree.ElementTree as ElementTree
from datetime import UTC, datetime

CAP_NAMESPACE = "urn:oasis:names:tc:emergency:cap:1.2"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _text(element: ElementTree.Element, name: str) -> str | None:
    for child in element:
        if _local_name(child.tag) == name.lower():
            value = "".join(child.itertext()).strip()
            if value:
                return value
    return None


def _normalize_cap_datetime(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _polygon(value: str) -> dict:
    coordinates: list[list[float]] = []
    for pair in re.split(r"\s+", value.strip()):
        if not pair:
            continue
        parts = pair.split(",")
        if len(parts) != 2:
            raise ValueError("CAP polygon coordinates must be latitude,longitude pairs")
        try:
            latitude, longitude = (float(part) for part in parts)
        except ValueError as exc:
            raise ValueError("CAP polygon contains invalid coordinates") from exc
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError("CAP polygon coordinate is outside WGS84 bounds")
        coordinates.append([longitude, latitude])
    if len(coordinates) < 4:
        raise ValueError("CAP polygon must contain at least four coordinate pairs")
    if coordinates[0] != coordinates[-1]:
        coordinates.append(coordinates[0])
    return {"type": "Polygon", "coordinates": [coordinates]}


def parse_cap_alert(payload: bytes) -> dict:
    """Parse a public CAP 1.2 alert without resolving external XML entities."""
    if not isinstance(payload, bytes) or not payload:
        raise ValueError("CAP payload must be non-empty bytes")
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)\b", payload, flags=re.IGNORECASE):
        raise ValueError("CAP XML must be safe: DTD and entity declarations are forbidden")
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError as exc:
        raise ValueError("CAP payload is not valid safe XML") from exc
    if _local_name(root.tag) != "alert" or root.tag.startswith("{") and not root.tag.startswith(
        "{" + CAP_NAMESPACE + "}"
    ):
        raise ValueError("Payload is not a CAP 1.2 alert")

    alert_fields = {
        "identifier": _text(root, "identifier"),
        "sender": _text(root, "sender"),
        "sent": (
            _normalize_cap_datetime(sent)
            if (sent := _text(root, "sent")) is not None
            else None
        ),
        "status": _text(root, "status"),
        "message_type": _text(root, "msgType"),
        "scope": _text(root, "scope"),
    }
    result = {"cap_version": "1.2", "cap_alert": alert_fields}
    references_raw = _text(root, "references")
    if references_raw:
        result_references = []
        for reference in references_raw.split():
            parts = reference.split(",")
            if len(parts) == 3:
                result_references.append(
                    {"sender": parts[0], "identifier": parts[1], "sent": parts[2]}
                )
        result["references_raw"] = references_raw
        result["references"] = result_references

    info = next((child for child in root if _local_name(child.tag) == "info"), None)
    if alert_fields["message_type"] is not None:
        result["alert_message_type"] = alert_fields["message_type"]
    if info is None:
        return result

    fields = {
        "language": "language",
        "category": "category",
        "event": "event",
        "urgency": "urgency",
        "severity": "severity",
        "certainty": "certainty",
        "effective": "effective",
        "onset": "onset",
        "expires": "expires",
        "headline": "headline",
        "description": "description",
        "instruction": "instruction",
        "web": "web",
    }
    for output_key, source_key in fields.items():
        value = _text(info, source_key)
        if value is not None:
            if output_key in {"effective", "onset", "expires"}:
                value = _normalize_cap_datetime(value)
            result["alert_" + output_key] = value

    areas = [child for child in info if _local_name(child.tag) == "area"]
    if areas:
        area = areas[0]
        description = _text(area, "areaDesc")
        if description:
            result["alert_area_description"] = description
        polygon_text = _text(area, "polygon")
        circles = []
        for node in area:
            if _local_name(node.tag) != "circle":
                continue
            parts = node.text.strip().split() if node.text else []
            if len(parts) != 2:
                raise ValueError("CAP circle must contain a center and radius")
            coordinates = parts[0].split(",")
            if len(coordinates) != 2:
                raise ValueError("CAP circle center must be latitude,longitude")
            try:
                latitude, longitude = (float(part) for part in coordinates)
                radius_m = float(parts[1])
            except ValueError as exc:
                raise ValueError("CAP circle contains invalid numeric values") from exc
            if not -90 <= latitude <= 90 or not -180 <= longitude <= 180 or radius_m <= 0:
                raise ValueError("CAP circle values are outside valid bounds")
            circles.append(
                {"center": [longitude, latitude], "radius_m": radius_m}
            )
        if circles:
            result["circles"] = circles
        if polygon_text:
            result["geometry"] = _polygon(polygon_text)
        geocodes = []
        for node in area:
            if _local_name(node.tag) == "geocode":
                name = _text(node, "valueName")
                value = _text(node, "value")
                if name and value:
                    geocodes.append({"name": name, "value": value})
        if geocodes:
            result["geocodes"] = geocodes
    return result
