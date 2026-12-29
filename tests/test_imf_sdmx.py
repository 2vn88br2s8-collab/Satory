import asyncio

import httpx
import pytest

from satory.imf_sdmx import (
    IMFSDMXStructureClient,
    build_imf_series_key,
    parse_imf_sdmx_structure,
)
from satory.ingestion.models import SourceFetchError


SDMX_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<mes:Structure
 xmlns:mes="http://www.sdmx.org/resources/sdmxml/schemas/v3_0/message"
 xmlns:str="http://www.sdmx.org/resources/sdmxml/schemas/v3_0/structure"
 xmlns:com="http://www.sdmx.org/resources/sdmxml/schemas/v3_0/common"
 xmlns:xml="http://www.w3.org/XML/1998/namespace">
 <mes:Structures>
  <str:Dataflows>
   <str:Dataflow id="IFS" agencyID="IMF" version="1.0">
    <com:Name xml:lang="en">International Financial Statistics</com:Name>
    <str:Structure>
     <com:Ref id="DSD_IFS" agencyID="IMF" version="1.0" class="DataStructure"/>
    </str:Structure>
   </str:Dataflow>
  </str:Dataflows>
  <str:DataStructures>
   <str:DataStructure id="DSD_IFS" agencyID="IMF" version="1.0">
    <str:DataStructureComponents>
     <str:DimensionList>
      <str:Dimension id="FREQ" position="1">
       <str:LocalRepresentation><str:Enumeration>
        <com:Ref id="CL_FREQ" agencyID="IMF" version="1.0"/>
       </str:Enumeration></str:LocalRepresentation>
      </str:Dimension>
      <str:Dimension id="REF_AREA" position="2">
       <str:LocalRepresentation><str:Enumeration>
        <com:Ref id="CL_AREA" agencyID="IMF" version="1.0"/>
       </str:Enumeration></str:LocalRepresentation>
      </str:Dimension>
      <str:Dimension id="INDICATOR" position="3"/>
      <str:TimeDimension id="TIME_PERIOD" position="4"/>
     </str:DimensionList>
    </str:DataStructureComponents>
   </str:DataStructure>
  </str:DataStructures>
  <str:Codelists>
   <str:Codelist id="CL_FREQ" agencyID="IMF" version="1.0">
    <str:Code id="A"><com:Name xml:lang="en">Annual</com:Name></str:Code>
    <str:Code id="M"><com:Name xml:lang="en">Monthly</com:Name></str:Code>
   </str:Codelist>
   <str:Codelist id="CL_AREA" agencyID="IMF" version="1.0">
    <str:Code id="US"><com:Name xml:lang="en">United States</com:Name></str:Code>
    <str:Code id="GB"><com:Name xml:lang="en">United Kingdom</com:Name></str:Code>
   </str:Codelist>
  </str:Codelists>
 </mes:Structures>
</mes:Structure>
"""


def test_parse_imf_sdmx_dataflow_dsd_and_codelists() -> None:
    result = parse_imf_sdmx_structure(SDMX_XML)
    assert len(result.dataflows) == 1
    flow = result.dataflows[0]
    assert flow.agency_id == "IMF"
    assert flow.id == "IFS"
    assert flow.name == "International Financial Statistics"
    assert flow.data_structure_id == "DSD_IFS"
    assert len(result.data_structures) == 1
    dsd = result.data_structures[0]
    assert [item.id for item in dsd.dimensions] == [
        "FREQ", "REF_AREA", "INDICATOR", "TIME_PERIOD"
    ]
    assert dsd.dimensions[-1].is_time_dimension
    assert dsd.codelists["IMF:CL_FREQ:1.0"].codes["A"] == "Annual"


def test_build_imf_sdmx_series_key_uses_dsd_order_and_codelists() -> None:
    dsd = parse_imf_sdmx_structure(SDMX_XML).data_structures[0]
    key = build_imf_series_key(
        dsd,
        {
            "FREQ": "A",
            "REF_AREA": ["US", "GB"],
            "INDICATOR": "PCPI_IX",
        },
    )
    assert key == "A.US+GB.PCPI_IX."
    with pytest.raises(ValueError, match="Unknown code"):
        build_imf_series_key(dsd, {"FREQ": "Q"})
    with pytest.raises(ValueError, match="Unknown IMF SDMX dimensions"):
        build_imf_series_key(dsd, {"UNKNOWN": "x"})


def test_imf_sdmx_parser_rejects_external_entities() -> None:
    payload = b"""<?xml version="1.0"?>
    <!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>
    <x>&e;</x>"""
    with pytest.raises(SourceFetchError, match="safe"):
        parse_imf_sdmx_structure(payload)


def test_imf_sdmx_client_uses_public_structure_endpoint() -> None:
    observed: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["accept"] = request.headers.get("accept")
        observed["language"] = request.headers.get("accept-language")
        return httpx.Response(200, content=SDMX_XML, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await IMFSDMXStructureClient(
                client=client, pin_dns=False
            ).fetch_structure("dataflow", agency="all", resource_id="all")

    result = asyncio.run(run())
    assert "/sdmx/v2/structure/dataflow/all/all/+/" in observed["url"]
    assert "format=sdmx-3.0" in observed["url"]
    assert observed["accept"] == "application/vnd.sdmx.structure+xml;version=3.0"
    assert observed["language"] == "en"
    assert result.dataflows[0].id == "IFS"


def test_imf_sdmx_client_caps_response_and_rejects_redirects() -> None:
    def oversized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b" " * 20, request=request)

    async def run_oversized():
        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            return await IMFSDMXStructureClient(
                client=client, pin_dns=False, max_response_bytes=10
            ).fetch_structure("dataflow")

    with pytest.raises(SourceFetchError, match="byte limit"):
        asyncio.run(run_oversized())

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example"}, request=request)

    async def run_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            return await IMFSDMXStructureClient(
                client=client, pin_dns=False
            ).fetch_structure("dataflow")

    with pytest.raises(SourceFetchError, match="redirects are disabled"):
        asyncio.run(run_redirect())
