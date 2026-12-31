# Satori server monitoring

This lightweight host check complements container health checks; it is not a metrics,
log aggregation, tracing, or alerting platform.

## Run manually

```sh
SATORI_DOMAIN=satori.example.com sh scripts/monitor-production.sh
```

The check verifies running Compose services, public HTTPS readiness (when a domain is
configured), and host filesystem usage. Exit status is non-zero on failures and critical
disk pressure. Run it from the deployment directory with Docker access.

## Schedule with systemd

Copy the unit templates from `infra/systemd/` to `/etc/systemd/system/`, edit the
service's `WorkingDirectory`, `User`, and `EnvironmentFile` paths, then run:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now satori-monitor.timer
systemctl list-timers satori-monitor.timer
```

Configure the host's normal alert delivery (for example, systemd journal forwarding or
an external uptime monitor) to notify on failed timer runs. Protect the environment file
and never put credentials in unit files or command-line arguments.

## Backups

`make backup` writes a custom-format PostgreSQL dump and a SHA-256 sidecar, verifies the
dump catalogue, and optionally uploads both to S3-compatible storage. Set
`SATORI_BACKUP_S3_URI=s3://bucket/prefix`; use
`SATORI_BACKUP_S3_KMS_KEY_ID` for SSE-KMS, otherwise S3 SSE-S3 is requested. This is
server-side encryption, not client-side encryption. Use a provider policy for immutable
retention/versioning and separately protect access credentials.

Restore only after a deliberate maintenance window:
`SATORI_CONFIRM_RESTORE=YES make restore BACKUP=/secure/path/file.dump`.
A matching `.sha256` sidecar is checked when present. Restore rehearsal must be performed
on a separate disposable environment; this script does not certify recovery of raw objects.


## Satori Shade service monitoring

When Shade is enabled (`SATORI_SHADE_CONTROL_SECRET` is present in the monitor's protected environment), `scripts/monitor-production.sh` also checks the Compose containers for Redis, `shade-docker-gateway`, and `shade-controller`. Each must be running and report Docker health status `healthy`; a missing container, missing healthcheck, unhealthy state, or failed Docker query makes the monitor exit non-zero. The check uses the same Compose file list supplied through `SATORI_COMPOSE_FILES`, so include the Shade and production overlays in that setting for a production Shade deployment.

The gateway readiness probe checks both Redis and the Docker Engine socket. The controller readiness probe checks its Redis lease and gateway dependency. These checks detect dependency outages but do not prove live Tor egress isolation, failover-safe fencing, certificate rotation, or user-visible browser operation. Keep one controller replica and use the separate release-gate rehearsals above.

After deploying the updated monitor, run `sh scripts/monitor-production.sh` manually and inspect `journalctl -u satori-monitor.service` after the next timer execution. The monitor does not restart or mutate services automatically.
