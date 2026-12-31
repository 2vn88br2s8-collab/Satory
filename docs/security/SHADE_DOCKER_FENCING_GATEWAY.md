# Satori Shade Docker fencing gateway

Status: implementation foundation only; not connected to the controller yet.

## What is implemented

`src/satori/shade_docker_gateway.py` is a private FastAPI process intended to be
the sole holder of the Docker Engine Unix socket. It currently provides:

- Redis-backed, atomic admission against the exact global controller lease and
  per-session lease values.
- A separate active-operation registration in both lease domains. Registrations
  are released after the complete HTTP response stream is consumed or the stream
  is closed; Redis expiry is the bounded crash-recovery fallback.
- A strict method/path/query allowlist for the Shade Engine operations currently
  used by the runtime.
- Bounded request and response bodies, a hard operation deadline, disabled
  redirects, disabled ambient proxy settings, and fail-closed Redis checks.
- Explicit rejection of Docker exec/attach and protocol-upgrade routes. Those
  require a bidirectional hijacked-stream implementation and cannot be treated
  as ordinary HTTP response streaming.

The gateway entry point is registered as `satori-shade-docker-gateway`.

## Not yet production fencing

This commit does **not** complete the Docker boundary migration:

1. `ShadeDockerEngine` still opens `docker.sock` directly.
2. The controller does not yet propagate both live lease values and the session
   digest to a gateway client for every Engine request.
3. The gateway is not deployed in Compose and has no dedicated socket-owning
   service boundary yet.
4. Docker exec/attach streaming is deliberately unsupported and must be
   implemented before any controller operation depends on it.
5. The new gateway tests have not yet been run in CI.

Do not mount the Docker socket into the public API or browser containers. Keep
the Shade controller private and at one replica until the adapter migration,
stream lifecycle, deployment isolation, and exact-head CI are complete.

## Intended deployment contract

The gateway needs the same Redis namespace as the controller and these settings:

- `SATORI_SHADE_REDIS_URL`
- `SATORI_SHADE_NAMESPACE` (default: `default`)
- `SATORI_SHADE_DOCKER_SOCKET` (default: `/var/run/docker.sock`)
- `SATORI_SHADE_DOCKER_API_VERSION` (default: `v1.45`)
- `SATORI_SHADE_DOCKER_MAX_OPERATION_SECONDS` (1–120; default: 120)

The controller adapter must call `POST /v1/engine` with
`X-Shade-Docker-Target` containing the unversioned Docker API path and the
three fencing headers: `X-Shade-Controller-Lease`,
`X-Shade-Session-Lease`, and `X-Shade-Session-Digest`. These values are
credentials and must only travel over a private authenticated network.

Before enabling the service, implement mTLS or an equivalent authenticated
private service identity between controller and gateway, then remove the
socket mount and direct Docker transport from the controller.
