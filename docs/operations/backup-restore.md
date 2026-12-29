# Database backup and restore

## Backup

Run from the repository root while the database container is healthy:

```bash
make backup
```

The script creates a PostgreSQL custom-format dump under `./backups`, validates
the archive with `pg_restore --list`, applies restrictive local permissions,
and keeps the newest 14 local dumps by default. Override the directory and
retention count with `SATORY_BACKUP_DIR` and `SATORY_BACKUP_KEEP`.

For an off-host copy, set `SATORY_BACKUP_S3_URI=s3://bucket/prefix` and ensure
the host has AWS CLI credentials and access to that bucket, then run the same
command. For S3-compatible providers, configure the AWS CLI endpoint using its
standard environment/configuration. Server-side encryption is requested with
AES256. Use a dedicated backup identity with write-only access where possible.

Database dumps do not contain PostgreSQL roles or external object-storage
objects. Keep database role provisioning in the deployment/bootstrap process.
For S3 raw objects, enable bucket versioning and a separately reviewed lifecycle
and retention policy; do not assume database retention automatically deletes
objects from the bucket.

## Restore

Restore replaces database objects and is destructive. First stop writes and
ensure a recent verified backup exists. Then run:

```bash
SATORY_CONFIRM_RESTORE=YES make restore BACKUP=./backups/satory_satory_YYYYMMDDTHHMMSSZ.dump
```

The script validates the archive, stops API/worker services, restores into the
configured database, and starts the API. Review the application and worker logs
afterward. Re-run `make db-init` only if the restore target is intentionally
being initialized rather than restored; do not apply migrations blindly over a
restored database.

## Operational limitations

- These scripts are a first operational baseline, not a substitute for managed
  database snapshots, point-in-time recovery, WAL archiving, or tested disaster
  recovery objectives.
- Schedule backups externally (systemd timer/cron or a managed scheduler) after
  deployment. No recurring schedule is enabled automatically.
- Test restoration on a disposable environment before relying on a backup.
