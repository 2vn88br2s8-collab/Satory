# Satori Shade production deployment

This overlay keeps the development Shade profile separate from production TLS and image-pinning requirements.

## Required operator configuration

Set these values in the uncommitted deployment environment:

- `SATORI_SHADE_TLS_DIR`: absolute host directory containing the TLS files listed below.
- `SATORI_SHADE_RUNTIME_BROWSER_IMAGE`: immutable browser image reference ending in `@sha256:<64 lowercase hex characters>`.
- `SATORI_SHADE_RUNTIME_GATEWAY_IMAGE`: immutable Tor image reference ending in `@sha256:<64 lowercase hex characters>`.
- `SATORI_SHADE_GATEWAY_SECRET`: independently generated random secret of at least 32 characters. It is shared by the controller and Docker gateway only.
- `SATORI_SHADE_CONTROL_SECRET`: separate random secret shared by the public API and Shade controller.
- `SATORI_REDIS_PASSWORD`: unique Redis password (at least 32 random characters); production Compose enables Redis authentication and uses `appendfsync always` with `noeviction`.

The TLS directory must contain:

- `gateway-server.crt` and `gateway-server.key`: gateway server certificate and private key.
- `controller-client-ca.crt`: CA bundle that validates the controller's client certificate.
- `ca.crt`: CA bundle used by the controller to validate the gateway server certificate.
- `controller-client.crt` and `controller-client.key`: controller's mTLS client identity.

Use a private CA or an appropriately constrained internal PKI. Do not commit secrets or private keys. Mount the directory read-only; rotate certificates through the host secret-management process.

## Start

Build and publish the browser and Tor images first, then resolve their immutable digests. Do not use `:dev`, `:latest`, or other mutable tags in production.

Validate the merged Compose configuration before starting:

```bash
docker compose \
  -f compose.yaml \
  -f compose.production.yaml \
  -f compose.shade.yaml \
  -f compose.shade.production.yaml \
  --profile shade config --quiet
```

Start the stack with the same file order:

```bash
docker compose \
  -f compose.yaml \
  -f compose.production.yaml \
  -f compose.shade.yaml \
  -f compose.shade.production.yaml \
  --profile shade up -d
```

The gateway refuses to start in production without mTLS and SHA-256 digest-pinned browser/Tor images. Production Redis requires `SATORI_REDIS_PASSWORD`; the gateway and controller use authenticated Redis URLs, and Redis uses AOF `appendfsync always` plus `noeviction`. The API uses HTTPS with a client certificate to reach the controller through Caddy; the controller itself does not configure a self-referential control URL. The Docker socket remains mounted only in the gateway service. Keep exactly one Shade controller replica until durable fencing authority and failover have been independently verified.

## Verification limits

A successful Compose config check proves only configuration rendering. It does not prove certificate validity, image provenance, Docker daemon isolation, Tor egress behavior, lease failover safety, or production readiness. Run the Shade integration/security suite against a disposable Docker daemon and perform a controlled deployment rehearsal before enabling users.


## Private controller ingress (31 December 2026)

The public API reaches the private Shade controller only through the internal Caddy mTLS listener on `https://caddy:8443`. The API is not attached to the controller-only `shade_control` network. Caddy is attached to that network and proxies to the controller's unexposed port 8081. The listener requires and verifies an API client certificate; the API validates the ingress server certificate against the configured CA and presents its client certificate. The existing controller-to-Docker-Gateway mTLS channel remains separate.

Provision the following files in `SATORI_SHADE_TLS_DIR` using an internal PKI. Do not commit private keys:

- `controller-ingress-server.crt` and `controller-ingress-server.key`: Caddy server identity for the internal ingress.
- `api-client-ca.crt`: CA allowed to authenticate API clients at Caddy.
- `api-client.crt` and `api-client.key`: API client identity.
- `api-server-ca.crt`: CA used by the API to verify Caddy's ingress server certificate.

The ingress server certificate must include the DNS SAN `caddy`, which is the API's configured TLS hostname. Use distinct server and client trust purposes, rotate certificates before expiry, and keep the directory read-only in containers. Caddy starts once the API process has started (not after its readiness probe), because API readiness itself verifies the controller through this ingress. Compose rendering verifies wiring only; it does not validate certificate issuance, chain correctness, revocation, or live TLS negotiation.
