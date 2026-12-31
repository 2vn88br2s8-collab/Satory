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
