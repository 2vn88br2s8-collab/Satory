#!/usr/bin/env python3
"""Exercise Shade lease fencing Lua scripts against a real Redis server."""
from __future__ import annotations

import asyncio
import os
import secrets

from redis import Redis

from satori.shadow_redis import RedisShadeControllerLease, ShadeControllerLeaseError


async def verify() -> None:
    url = os.environ.get("SATORI_SHADE_FENCING_REDIS_URL")
    if not url:
        raise SystemExit("SATORI_SHADE_FENCING_REDIS_URL is required")
    client = Redis.from_url(url, decode_responses=True, socket_connect_timeout=2)
    client.ping()
    key = f"satori:ci:shade-fencing:{secrets.token_hex(12)}:controller"
    first = RedisShadeControllerLease(client, key, ttl_ms=30_000)
    second: RedisShadeControllerLease | None = None
    try:
        await first.__aenter__()
        first_epoch = first.fencing_token
        if first_epoch is None or not await first.begin_docker_operation(
            "operation_" + secrets.token_hex(12)
        ):
            raise AssertionError("first lease failed to admit its Docker operation")
        operation_id = next(
            member
            for member in client.zrange(key + ":docker-active", 0, -1)
        )

        # Model lease expiry/failover while a previously admitted Docker request
        # is still draining. The successor must not acquire during that window.
        client.delete(key)
        second = RedisShadeControllerLease(
            client, key, ttl_ms=30_000, acquire_timeout_ms=150
        )
        try:
            await second.__aenter__()
        except ShadeControllerLeaseError:
            pass
        else:
            raise AssertionError("successor acquired while prior Docker operation was active")

        if not await first.end_docker_operation(operation_id):
            raise AssertionError("prior Docker operation registration did not drain")
        second._acquire_timeout_ms = 2_000
        await second.__aenter__()
        second_epoch = second.fencing_token
        if second_epoch is None or second_epoch <= first_epoch:
            raise AssertionError("fencing epoch did not increase monotonically")
        await first.__aexit__(None, None, None)
        if client.get(key) != second.lease_value:
            raise AssertionError("stale owner release removed the successor lease")
        print(
            "Redis fencing integration passed: single-writer, active-operation drain, "
            "monotonic epoch, stale-release protection"
        )
    finally:
        if second is not None and second.lease_value is not None:
            await second.__aexit__(None, None, None)
        elif first.lease_value is not None:
            await first.__aexit__(None, None, None)
        client.delete(key, key + ":fence", key + ":docker-active")
        client.close()


if __name__ == "__main__":
    asyncio.run(verify())
