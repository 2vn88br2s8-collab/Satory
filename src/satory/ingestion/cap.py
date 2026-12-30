"""Common Alerting Protocol (CAP) 1.2 extraction from RSS/Atom entries."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any
from xml.etree.ElementTree import Element

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

_CAP_NS = "urn:oasis:names:tc:emergency:cap:1.2"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(node: Element, name: str) -> list[Element]:
    return [child for child in node if _local(child.tag) == name]


def _first(node: Element, name: str) -> str | None:
    values = _children(node, name)
    if not values:
        return None
    value = "".join(values[0].itertext()).strip()
    return value or None


def _parse_time(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _polygon(value: str) -> list[list[float]] | None:
    points: list[list[float]] = []
    try:
        for pair in value.split():
            lat_text, lon_text = pair.split(",", 1)
            lat, lon = float(lat_text), float(lon_text)
            if not (math.isfinite(lat) and math.isfinite(lon)):
                return None
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return None
            points.append([lon, lat])
    except (ValueError, TypeError):
        return None
    if len(points) < 4:
        return None
    if points[0] != points[-1]:
        return None
    return points


def parse_cap_alert(payload: bytes) -> dict[str, Any]:
    """Parse a CAP 1.2 alert securely; preserve semantics and valid polygon geometry."""
    try:
        root = ElementTree.fromstring(payload)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise ValueError("CAP payload is not safe, well-formed XML") from exc

    if _local(root.tag) != "alert":
        raise ValueError("CAP payload root must be alert")
    if root.tag.startswith("{") and root.tag[1:].split("}", 1)[0] != _CAP_NS:
        raise ValueError("CAP alert namespace must be CAP 1.2")

    alert: dict[str, Any] = {
        "identifier": _first(root, "identifier"),
        "sender": _first(root, "sender"),
        "sent": _parse_time(_first(root, "sent")),
        "status": _first(root, "status"),
        "message_type": _first(root, "msgType"),
        "source": _first(root, "source"),
        "scope": _first(root, "scope"),
        "references": _first(root, "references"),
        "incidents": _first(root, "incidents"),
    }

    infos: list[dict[str, Any]] = []
    polygons: list[list[list[float]]] = []
    circles: list[str] = []
    area_descriptions: list[str] = []
    for info in _children(root, "info"):
        record: dict[str, Any] = {}
        for field in (
            "language", "event", "urgency", "severity", "certainty",
            "headline", "description", "instruction", "responseType",
            "senderName", "web", "contact",
        ):
            value = _first(info, field)
            if value is not None:
                record[field] = value
        for field in ("effective", "onset", "expires"):
            value = _parse_time(_first(info, field))
            if value is not None:
                record[field] = value

        categories = [_first(info, "category") for _ in _children(info, "category")]
        record["categories"] = [value for value in categories if value]
        areas: list[dict[str, Any]] = []
        for area in _children(info, "area"):
            area_record: dict[str, Any] = {}
            description = _first(area, "areaDesc")
            if description:
                area_record["description"] = description
                area_descriptions.append(description)
            for polygon_element in _children(area, "polygon"):
                raw = "".join(polygon_element.itertext()).strip()
                parsed = _polygon(raw)
                if parsed:
                    polygons.append(parsed)
                area_record.setdefault("polygons_raw", []).append(raw)
            for circle_element in _children(area, "circle"):
                raw = "".join(circle_element.itertext()).strip()
                circles.append(raw)
                area_record.setdefault("circles", []).append(raw)
            geocodes = []
            for geocode in _children(area, "geocode"):
                geocodes.append({
                    "name": _first(geocode, "valueName"),
                    "value": _first(geocode, "value"),
                })
            if geocodes:
                area_record["geocodes"] = geocodes
            areas.append(area_record)
        if areas:
            record["areas"] = areas
        infos.append(record)

    geometry = None
    if len(polygons) == 1:
        geometry = {"type": "Polygon", "coordinates": [polygons[0]]}
    elif polygons:
        geometry = {"type": "MultiPolygon", "coordinates": [[ring] for ring in polygons]}

    primary = infos[0] if infos else {}
    return {
        "cap_version": "1.2",
        "cap_alert": alert,
        "cap_info": infos,
        "cap_circles": circles,
        "cap_area_descriptions": list(dict.fromkeys(area_descriptions)),
        "provider": "Common Alerting Protocol",
        "event_type": primary.get("event"),
        "alert_severity": primary.get("severity"),
        "alert_urgency": primary.get("urgency"),
        "alert_certainty": primary.get("certainty"),
        "alert_status": alert.get("status"),
        "alert_message_type": alert.get("message_type"),
        "alert_effective": primary.get("effective"),
        "alert_onset": primary.get("onset"),
        "alert_expires": primary.get("expires"),
        "alert_area_description": "; ".join(dict.fromkeys(area_descriptions)) or None,
        "alert_description": primary.get("description"),
        "alert_instruction": primary.get("instruction"),
        "alert_sender_name": primary.get("senderName"),
        "alert_headline": primary.get("headline"),
        "geometry": geometry,
    }
