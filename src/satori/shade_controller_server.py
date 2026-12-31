"""Standalone private Shade controller process.

Run behind a private TLS/mTLS ingress. The Docker fencing gateway is the sole
Docker-socket owner; this process reaches it through authenticated mTLS.
"""
from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException

from satori.core.config import Settings, get_settings
from satori.shade_browser_transport import ShadeDockerBrowserTransport
from satori.shade_control_api import create_shade_control_router
from satori.shade_controller import ShadeSessionController
from satori.shade_docker import ShadeDockerEngine
from satori.shade_janitor import ShadeRuntimeJanitor
from satori.shade_runtime import ShadeSessionOrchestrator
from satori.shadow_redis import RedisShadowSessionBroker


def create_shade_controller_app(
    settings: Settings | Any | None = None,
    *,
    broker: Any | None = None,
    engine: Any | None = None,
    browser_transport: Any | None = None,
) -> FastAPI:
    """Build the private control-plane app; dependencies are injectable for tests."""
    config = settings or get_settings()
    if not config.redis_url:
        raise ValueError("private Shade controller requires shared Redis")
    if not config.shade_control_secret:
        raise ValueError("private Shade controller requires a shared bearer secret")
    if not config.shade_runtime_browser_image or not config.shade_runtime_gateway_image:
        raise ValueError("private Shade controller requires fixed browser and gateway images")

    if getattr(config, "environment", "development").lower() == "production":
        images = (
            config.shade_runtime_browser_image,
            config.shade_runtime_gateway_image,
        )
        if any(
            not isinstance(image, str)
            or not re.fullmatch(r"\S+@sha256:[0-9a-f]{64}", image)
            for image in images
        ):
            raise ValueError("production Shade images must use immutable sha256 digests")
        gateway_url = config.shade_docker_gateway_url
        if not gateway_url or not config.shade_docker_gateway_secret:
            raise ValueError("production Shade controller requires the Docker fencing gateway")
        if not isinstance(gateway_url, str) or not gateway_url.startswith("https://"):
            raise ValueError("production Shade controller requires an HTTPS Docker gateway")
        if not all((
            config.shade_docker_gateway_ca_file,
            config.shade_docker_gateway_client_cert_file,
            config.shade_docker_gateway_client_key_file,
        )):
            raise ValueError(
                "production Shade controller requires gateway mTLS client identity and CA"
            )

    session_broker = broker or RedisShadowSessionBroker(
        config.redis_url, namespace=config.shade_namespace
    )
    docker_engine = engine or ShadeDockerEngine(
        config.shade_docker_socket_path,
        gateway_url=config.shade_docker_gateway_url,
        gateway_secret=(
            config.shade_docker_gateway_secret.get_secret_value()
            if config.shade_docker_gateway_secret else None
        ),
        gateway_ca_file=config.shade_docker_gateway_ca_file,
        gateway_client_cert_file=config.shade_docker_gateway_client_cert_file,
        gateway_client_key_file=config.shade_docker_gateway_client_key_file,
    )
    orchestrator = ShadeSessionOrchestrator(
        docker_engine,
        browser_image=config.shade_runtime_browser_image,
        gateway_image=config.shade_runtime_gateway_image,
        max_sessions=config.shade_runtime_max_sessions,
    )
    browser_client = browser_transport or ShadeDockerBrowserTransport(
        config.shade_docker_socket_path,
        gateway_url=config.shade_docker_gateway_url,
        gateway_secret=(
            config.shade_docker_gateway_secret.get_secret_value()
            if config.shade_docker_gateway_secret else None
        ),
        gateway_ca_file=config.shade_docker_gateway_ca_file,
        gateway_client_cert_file=config.shade_docker_gateway_client_cert_file,
        gateway_client_key_file=config.shade_docker_gateway_client_key_file,
    )
    controller = ShadeSessionController(session_broker, orchestrator, browser_client)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Hold one exclusive controller epoch for the process lifetime. Browser
        # operations then share this epoch while independent session leases retain
        # cross-session concurrency; a second controller cannot start alongside it.
        process_lease = session_broker.controller_lease()
        await process_lease.__aenter__()
        pin_lease = getattr(session_broker, "pin_controller_lease", None)
        if pin_lease is not None:
            pin_lease(process_lease)
        stop_event = asyncio.Event()
        janitor = ShadeRuntimeJanitor(
            orchestrator,
            session_broker.controller_lease,
            session_broker.is_digest_active,
            session_lease_provider=session_broker.session_lease_for_digest,
            interval_seconds=60,
        )
        janitor_task = asyncio.create_task(janitor.run(stop_event))
        try:
            yield
        finally:
            stop_event.set()
            try:
                await janitor_task
            finally:
                unpin_lease = getattr(session_broker, "unpin_controller_lease", None)
                if unpin_lease is not None:
                    unpin_lease(process_lease)
                await process_lease.__aexit__(None, None, None)
                if browser_transport is None:
                    await browser_client.aclose()
                if engine is None:
                    await docker_engine.aclose()
                if broker is None:
                    session_broker.close()

    app = FastAPI(
        title="Satori Shade Private Controller",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.include_router(
        create_shade_control_router(
            controller,
            shared_secret=config.shade_control_secret.get_secret_value(),
        )
    )

    @app.get("/health/live", include_in_schema=False)
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready() -> dict[str, str]:
        try:
            redis_ready = await asyncio.to_thread(session_broker.ping)
            docker_ready = await docker_engine.ping()
            if not redis_ready or not docker_ready:
                raise RuntimeError("dependency unavailable")
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail="controller dependency unavailable"
            ) from exc
        return {"status": "ready"}

    return app


def main() -> None:
    """Start behind a private TLS/mTLS proxy; never publish this port publicly."""
    import uvicorn

    config = get_settings()
    uvicorn.run(
        create_shade_controller_app(config),
        host=config.shade_controller_bind_host,
        port=config.shade_controller_port,
        proxy_headers=False,
        server_header=False,
        date_header=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
