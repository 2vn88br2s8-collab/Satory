# Satori production deployment

This deployment overlay provides a single-host production baseline for the core API,
PostgreSQL/PostGIS/pgvector, Redis, the ingestion worker, and automatic HTTPS through Caddy.
It does not claim that Satori Shade is production-ready: the Shade controller still accesses
Docker Engine directly and must remain isolated on a dedicated host with one controller until
a real Docker-boundary fencing gateway is implemented.

## Server prerequisites

- A supported Linux server with Docker Engine and the Docker Compose v2 plugin.
- A DNS A/AAAA record for the deployment hostname pointing to this server.
- Inbound TCP 80/443 and UDP 443 allowed; SSH restricted to trusted administrators.
- Enough disk for PostgreSQL, raw source objects, backups, and container images.
- A tested off-host backup destination. A Docker volume on the same server is not a backup.

## Configure secrets

Copy `.env.example` to `.env`, then replace development placeholders. Keep `.env` out of
Git and restrict it to the deployment operator (mode 0600). Generate independent database and Redis passwords with `openssl rand -hex 32`; this produces
URL-safe credentials for the connection URLs below. Generate encryption keys using the
specific command documented beside each key. Do not reuse OIDC, database, or application credentials.

Required production variables:

- `SATORI_DOMAIN`
- `SATORI_POSTGRES_ADMIN_USER`, `SATORI_POSTGRES_ADMIN_PASSWORD`, `SATORI_POSTGRES_DB`
- `SATORI_APP_DB_PASSWORD`, `SATORI_WORKER_DB_PASSWORD`, `SATORI_REDIS_PASSWORD`
- `SATORI_DATABASE_URL`, `SATORI_INGESTION_DATABASE_URL`, `SATORI_MIGRATION_DATABASE_URL`
- `SATORI_OIDC_ISSUER`, `SATORI_OIDC_AUDIENCE`, `SATORI_OIDC_JWKS_URL`
- `SATORI_AI_CREDENTIALS_ENCRYPTION_KEY`

The three database URLs must use the matching least-privilege roles and the password values above.
Use the actual OIDC issuer, audience and JWKS URL issued by the selected identity provider.
Provision the initial Satori user and workspace membership through the reviewed administrative
process; this deployment does not auto-provision identities.

## Deploy

Run from the repository root:

```sh
chmod 0600 .env
sh scripts/deploy-production.sh
```

The script validates the merged Compose model, builds the API/worker images, starts and health-checks
PostgreSQL and Redis, applies Alembic migrations, then starts the API, worker and Caddy. Caddy
obtains and renews public TLS certificates automatically. Only Caddy publishes host ports; the
database, Redis and API remain on the private Compose network.

## Verify

- `https://YOUR_DOMAIN/health/live` returns liveness.
- `https://YOUR_DOMAIN/health/ready` returns readiness only when database and shared Redis are
  available, and when configured Shade dependencies respond.
- Complete a real OIDC login and verify authenticated `/api/v1/me` and workspace-scoped routes.
- Run an ingestion smoke test using a reviewed, enabled source.
- Confirm that logs contain no bearer tokens, API keys, database URLs or raw secrets.

## Backups, monitoring and recovery

See [Monitoring and Recovery](MONITORING_AND_RECOVERY.md). `make backup` writes a custom-format
PostgreSQL dump plus SHA-256 manifest and can upload both to S3-compatible storage. Configure
off-host retention and rehearse restores on a disposable server. PostgreSQL backups do not
include raw objects; configure S3-compatible raw storage or separately back up the raw volume.
Redis is operational state and is not the canonical source of truth.

## Current limitations / release gates

- This is a single-host deployment baseline, not a high-availability topology.
- Live OIDC provider round-trip and initial-user provisioning must be verified with the real
  identity provider and a provisioned test account.
- Live provider integrations and their source-specific licences/retention rules must be reviewed.
- Object storage defaults to a persistent local volume; configure S3-compatible storage and
  lifecycle/retention policies for durable off-host raw-object protection.
- Shade Docker-boundary fencing gateway, isolated controller deployment, and full stream-lifetime
  fencing are not implemented. Do not expose Shade controller publicly or run multiple controllers.
- Monitoring here is basic host health checking; metrics, central logs and alert routing still need
  an operational stack and external configuration.
