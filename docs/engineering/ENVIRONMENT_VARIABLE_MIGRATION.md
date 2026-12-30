# Satori environment variable migration

Satori now prefers the `SATORI_*` environment prefix. The previous `SATORY_*` prefix remains supported for existing deployments.

## Precedence

For a setting with both names present, the value is selected in this order:

1. Explicit constructor argument.
2. `SATORI_*` process environment.
3. `SATORY_*` process environment.
4. `SATORI_*` value from `.env`.
5. `SATORY_*` value from `.env`.

Use only one prefix per setting where possible. If both are set, the new `SATORI_*` process variable wins.

## Compose

Compose exports canonical `SATORI_*` names and falls back to matching legacy `SATORY_*` variables, so existing `.env` files continue to work. New deployments should copy `.env.example` and use `SATORI_*`.

The FAOSTAT bearer token is passed only to the ingestion worker, not the public API container.

## Compatibility boundary

This change does not rename persistent database names, PostgreSQL roles, Docker volumes, raw-storage mount paths, or historical source directories. Those names may be referenced by existing deployments and require separate data-safe migrations.

Do not remove `SATORY_*` support until deployment inventories confirm that no active environment depends on it.
