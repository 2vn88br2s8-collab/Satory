import asyncio
from xml.etree import ElementTree

import httpx
import pytest

from satory.ingestion.cap import parse_cap_alert
from satory.ingestion.models import SourceFetchError
from satory.ingestion.rss import RSSAdapter


CAP = b"""<?xml version="1.0" encoding="UTF-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
  <identifier>issuer.example/123</identifier>
  <sender>alerts@issuer.example</sender>
  <sent>2026-12-29T10:00:00+00:00</sent>
  <status>Actual</status>
  <msgType>Alert</msgType>
  <scope>Public</scope>
  <info>
    <language>en-US</language>
    <category>Met</category>
    <event>Severe Weather</event>
    <urgency>Immediate</urgency>
    <severity>Severe</severity>
    <certainty>Observed</certainty>
    <effective>2026-12-29T10:00:00Z</effective>
    <onset>2026-12-29T10:05:00Z</onset>
    <expires>2026-12-29T11:00:00Z</expires>
    <headline>Test warning</headline>
    <description>Synthetic alert fixture</description>
    <instruction>Move to safety.</instruction>
    <web>https://issuer.example/alerts/123</web>
    <area>
      <areaDesc>Example district</areaDesc>
      <polygon>50.0,30.0 50.0,31.0 51.0,31.0 50.0,30.0</polygon>
      <geocode><valueName>EXAMPLE</valueName><value>123</value></geocode>
    </area>
  </info>
</alert>
"""


def test_cap_parser_preserves_alert_semantics_and_polygon() -> None:
    result = parse_cap_alert(CAP)
    assert result["cap_version"] == "1.2"
    assert result["cap_alert"]["identifier"] == "issuer.example/123"
    assert result["alert_message_type"] == "Alert"
    assert result["alert_severity"] == "Severe"
    assert result["alert_urgency"] == "Immediate"
    assert result["alert_certainty"] == "Observed"
    assert result["alert_onset"] == "2026-12-29T10:05:00+00:00"
    assert result["alert_area_description"] == "Example district"
    assert result["geometry"] == {
        "type": "Polygon",
        "coordinates": [[[30.0, 50.0], [31.0, 50.0], [31.0, 51.0], [30.0, 50.0]]],
    }


def test_cap_parser_rejects_external_entity_payload() -> None:
    payload = b"""<?xml version="1.0"?>
    <!DOCTYPE alert [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
    <alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
      <identifier>&xxe;</identifier>
    </alert>"""
    with pytest.raises(ValueError, match="safe"):
        parse_cap_alert(payload)


def test_rss_adapter_extracts_embedded_cap_alert() -> None:
    feed = ElementTree.Element("feed", xmlns="http://www.w3.org/2005/Atom")
    entry = ElementTree.SubElement(feed, "entry")
    ElementTree.SubElement(entry, "id").text = "feed-item-123"
    content = ElementTree.SubElement(entry, "content", type="application/xml")
    content.append(ElementTree.fromstring(CAP))
    payload = ElementTree.tostring(feed, encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await RSSAdapter(client).fetch(
                "https://issuer.example/alerts.atom",
                access_method="atom",
                feed_format="atom",
            )

    result = asyncio.run(run())
    assert len(result.items) == 1
    item = result.items[0]
    assert item.external_id == "issuer.example/123"
    assert item.canonical_url == "https://issuer.example/alerts/123"
    assert item.title == "Test warning"
    assert item.metadata["provider"] == "Common Alerting Protocol"
    assert item.metadata["geometry"]["type"] == "Polygon"
