import asyncio

import httpx

from satory.ilostat import ILOSTATDataClient


def test_ilostat_client_accepts_semiannual_periods() -> None:
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, content=b"TIME_PERIOD,OBS_VALUE\n2024-S1,2\n", request=request
                )
            )
        ) as client:
            return await ILOSTATDataClient(client=client, pin_dns=False).fetch_data(
                "ILO,DF_TEST", start_period="2024-S1", end_period="2024-S2"
            )

    result = asyncio.run(run())
    assert result.observations[0]["TIME_PERIOD"] == "2024-S1"
