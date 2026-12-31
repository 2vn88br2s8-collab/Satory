# Satori Shade Docker fencing gateway

Status: integrated development path; production release gates remain open.

## Architecture now in the branch

- `shade-docker-gateway` is the only service in the Shade Compose profile that mounts `/var/run/docker.sock`. It is attached only to the dedicated internal `shade_gateway` network shared with the controller and Redis; it is not attached to the API-facing `shade_control` network or the general default network.
- `shade-controller` routes Docker Engine lifecycle calls and browser-agent exec transport through the private gateway. It does not mount the Docker socket.
- The public API calls the private controller over `shade_control`; it is not attached to `shade_gateway` and has no Docker socket or Engine client.
- The controller acquires one exclusive Redis controller lease for its process lifetime. The lease is renewed continuously and checked on each operation. Per-session leases allow independent browser sessions to operate concurrently.
- The gateway validates the exact controller and session lease values in Redis, registers each Docker operation in both active-operation sets, and retains the registration until the complete response stream is consumed or closed.
- Docker exec create/start/inspect routes are allowed only for managed browser containers. Exec-start response streaming is bounded and covered by the same operation admission lifecycle.
- Resource creation labels and deterministic names are bound to the request's session digest. Before operating on a container or network ID/name, the gateway inspects it and verifies its managed/session labels. Cross-session resource operations fail closed.
- Request/response limits, hard deadlines, strict path/method/query allowlists, disabled redirects and ambient proxy routing, and gateway bearer authentication are enforced.

## Local development deployment

Build the two runtime images first:

```sh
docker compose -f compose.yaml -f compose.shade.yaml --profile shade-build build shade-browser-image shade-tor-image
```

Set independent random secrets in `.env`:

- `SATORI_SHADE_CONTROL_SECRET` — API-to-controller bearer credential.
- `SATORI_SHADE_GATEWAY_SECRET` — controller-to-Docker-gateway bearer credential.

Use at least 32 random bytes for each. Then start the profile:

```sh
docker compose -f compose.yaml -f compose.shade.yaml --profile shade up -d --build
```

The gateway listens only on the dedicated internal `shade_gateway` network shared with Redis and the controller. The API cannot connect to the gateway network. The controller and API do not receive a Docker socket mount. The Compose validation script checks exclusive socket ownership and network separation.

## Remaining release gates

1. The Compose profile is for local/private development only. The gateway supports server TLS plus mandatory client-certificate verification when all three `SATORI_SHADE_GATEWAY_TLS_CERT`, `SATORI_SHADE_GATEWAY_TLS_KEY`, and `SATORI_SHADE_GATEWAY_CLIENT_CA` paths are configured. Production gateway startup refuses to run without mTLS. The controller client validates the configured CA and presents its client certificate; production settings require both. API-to-controller TLS still needs a private ingress or separately managed TLS termination and certificate lifecycle.
2. The Docker gateway's HTTP response stream is fenced; Docker protocol upgrades/hijacked connections are explicitly rejected. If future browser features require upgraded streams, implement and test a full-duplex bridge before enabling them.
3. The controller's process lease is intentionally single-writer. Keep exactly one controller replica; a second instance must fail to acquire the Redis lease.
4. Validate the exact branch head with all CI jobs, then run a real Docker integration test covering provisioning, browser exec streaming, identity rotation, revoke, janitor cleanup, gateway restart and Redis outage.
   CI now also runs `scripts/verify-shade-redis-fencing.py` against an ephemeral real Redis server to verify atomic single-writer acquisition, active-operation drain, monotonic epoch increments and stale-release protection. This is a Redis behavior check, not a failover/consensus guarantee.
5. Exercise controller lease loss and gateway process termination with real Docker/Redis. Confirm stale operations stop and successor admission waits for active streams or bounded expiry.
6. Do not treat a green unit/Compose check as a production deployment or live Tor egress validation.

## Configuration

Gateway process:

- `SATORI_SHADE_REDIS_URL`
- `SATORI_SHADE_NAMESPACE` (default: `default`)
- `SATORI_SHADE_GATEWAY_SECRET`
- `SATORI_SHADE_DOCKER_SOCKET` (default: `/var/run/docker.sock`)
- `SATORI_SHADE_DOCKER_API_VERSION` (default: `v1.45`)
- `SATORI_SHADE_DOCKER_MAX_OPERATION_SECONDS` (1–120; default: 120)

Controller:

- `SATORI_SHADE_DOCKER_GATEWAY_URL`
- `SATORI_SHADE_DOCKER_GATEWAY_SECRET`
- `SATORI_SHADE_CONTROL_SECRET`
- `SATORI_SHADE_RUNTIME_BROWSER_IMAGE`
- `SATORI_SHADE_RUNTIME_GATEWAY_IMAGE`

Never expose the gateway port publicly or mount the Docker socket into the API, controller, or browser containers.


## Browser relay migration and mTLS — 31 December 2026

- Added a dedicated POST /v1/browser/relay endpoint. It accepts only the fixed browser-agent method/path combinations and bounded JSON payloads; it never accepts an arbitrary Docker command.
- The gateway verifies the exact browser container ID/name, the managed label and the session digest before running the fixed Python relay. Docker exec output is streamed and bounded, multiplex frames are validated, exit state is checked, and staged request files are removed best-effort.
- Browser relay admission validates and registers both the pinned process-controller lease and the per-session lease. The active-operation records remain until the relay and cleanup path complete; session successor acquisition and controller successor acquisition both wait for admitted operations.
- The private controller now pins one controller lease for its process lifetime. Browser calls share that epoch while session leases preserve per-session serialization; controller process lease loss invalidates gateway admission.
- Production controller startup requires gateway configuration. Both the lifecycle engine and browser transport use the gateway when configured; the browser transport does not construct a direct Docker socket client in that mode.
- Gateway listener mTLS is mandatory: TLS server certificate/key plus a trusted client CA. Controller gateway clients validate the gateway CA and present a client certificate/key. The 256-bit shared secret remains an additional check.
- compose.shade.yaml socket-owner deployment is still not completed; do not deploy until the gateway service, private controller network, certificate mounts and health checks are validated together.


## Gateway hardening increment — 31 December 2026

- Docker inventory responses from `/containers/json` and `/networks` are filtered by the exact `io.satori.shade.session` label before being returned. A session cannot enumerate another session's containers or networks through list endpoints.
- Browser relay method validation is type-safe for hostile JSON values; malformed non-string methods return a controlled rejection rather than an unhandled type error.
- Compose now puts the gateway on a dedicated internal network shared only with Redis and the private controller. The public API is not a member of that network. The gateway is the sole Docker-socket owner.
- Gateway mTLS is now conditional for development and mandatory at process startup when `SATORI_ENVIRONMENT=production`. The readiness probe supports both HTTP development and mTLS production modes.
- The controller broker and gateway now use the same configured Shade namespace. Compose validation checks the socket-owner and network-membership invariants.
- Exact-head CI and live Docker/Redis fault-injection are still required. Do not infer production readiness from the code or Compose profile alone.
