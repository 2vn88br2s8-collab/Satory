# Satori Shade Docker fencing gateway

Status: adapter foundation connected for controller lifecycle mutations and janitor cleanup; full Docker boundary migration remains incomplete.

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

1. `ShadeDockerEngine` can use the gateway for lifecycle calls, but retains its direct-socket fallback; `ShadeDockerBrowserTransport` still opens `docker.sock` directly for browser relay/exec.
2. Controller create, identity replacement, revoke and janitor cleanup now bind the exact controller/session lease values plus session digest to gateway calls. Browser relay calls are not migrated.
3. The gateway is not deployed in Compose and has no dedicated socket-owning
   service boundary yet.
4. Docker exec/attach remains deliberately unsupported by the gateway. Browser relay still uses direct Docker Engine access until a bounded server-side exec relay is implemented.
5. Exact-head CI is pending; no tests are claimed passed.

Do not mount the Docker socket into the public API or browser containers. Keep the Shade controller private and at one replica. Do not enable gateway-only deployment until browser relay is migrated, all Docker operations use the gateway, and the Compose socket boundary is validated.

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

The controller gateway client now authenticates with a shared secret and production configuration requires HTTPS. Before enabling the service, add mTLS or an equivalent private service identity, migrate browser exec/relay, deploy the gateway as the sole socket owner, and remove all controller socket mounts.


## Dual-lease janitor integration (31 December 2026)

- Controller lifecycle operations now place Docker Engine calls inside a context carrying the exact live controller lease, per-session lease, and SHA-256 session digest.
- Janitor cleanup now acquires the same per-session lease before deleting runtimes or orphan networks and binds both lease values to the gateway context. Lost controller ownership is no longer swallowed as an ordinary orphan-network cleanup failure.
- Gateway request bodies are bounded while streaming into memory, not only checked after an unbounded read. Production gateway URLs require HTTPS; gateway base URLs with ambiguous paths are rejected.
- ShadeDockerEngine can be configured with SATORI_SHADE_DOCKER_GATEWAY_URL and SATORI_SHADE_DOCKER_GATEWAY_SECRET. The private controller server passes these settings into the adapter.
- This is not yet an exclusive Docker boundary: browser relay remains on the direct socket and Compose has not been split into a gateway socket-owner service plus a socket-free controller.
