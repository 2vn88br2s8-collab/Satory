# Engineering handoff

Last updated: 2026-12-30 (UTC)
Repository: https://github.com/2vn88br2s8-collab/Satory
Active PR: https://github.com/2vn88br2s8-collab/Satory/pull/2
Feature branch: `feature/reintegrate-global-statistics`
Base branch: `main`

## Current state

- PR #2 restores seven public-data clients: World Bank, Eurostat, FRED, IMF SDMX, OECD, UNdata, and CKAN.
- Six focused test modules were restored; `defusedxml>=0.7.1,<1.0` was added for safe IMF SDMX XML parsing.
- Added migration `0013_statistical_dimensions` on the feature branch. It adds provider dataset identifiers, observation idempotency keys and metadata, queryable observation dimensions, and a unique country-place key.
- Restored `statistics_repository.py` and `statistics_service.py` for policy-gated World Bank persistence.
- Restored provider service modules for FRED, Eurostat, OECD and UNdata; they are not yet wired into the worker.
- Restored CKAN catalog repository/service and wired `ckan_catalog_json` endpoints through repository lookup, scheduler and worker.
- Added World Bank JSON support to the current endpoint repository and scheduler, and wired the World Bank service into the worker.
- Added `scripts/verify_statistics_integration.py` and invoked it from `scripts/verify-ingestion-ci.sh`; it checks scheduler eligibility, first persistence, repeated-snapshot idempotency, one dataset/version/observation, and three dimensions. The synthetic endpoint is inserted by the privileged CI seed, not by the worker role.
- Extended `database/ddl/verify_schema.sql` to assert the statistical persistence schema, idempotency indexes, and worker write permissions.
- The change is intentionally isolated from `main`; do not merge until CI is green and persistence compatibility tests pass.
- Snapshot recovery branch remains preserved: `recovery/statistics-snapshot-2026-12-30`. Do not merge its old history wholesale; selectively port compatible code.
- The CAP parser and RSS/Atom embedded-CAP extraction are on main.

## CI record

- Main CI run #576 (run ID `52689090116`, commit `bdcd24efe7aaed77bb129f2c20e49e5cf8a882bc`) passed all three jobs: Python tests, frontend 3D globe build, and PostgreSQL integration.
- The two regressions found in main run #568 were fixed: CAP timestamps are normalized to UTC ISO format; NASA EONET canonical URLs prefer provider links. The green #576 run includes both fixes.
- Feature PR runs #549–#580 were superseded/cancelled as additional fixes and integration checks landed. No feature-branch green result is claimed yet.
- Feature run #584 (run ID `52689379880`) reached Ruff and reported 2 long SQL allowlist lines plus 1 FRED test import-order issue. Fixed in feature commits `216fdfd96c413de52ad46446d740bdd29f81621a`, `36820d31cf2eaaaa4716470789b5e47f2828be81`, and `dde6c019ac179cff34604bcf77c5eb34e93dcc5b`. A fresh run is required before pytest/database results can be claimed.
- Latest feature head after these fixes: `dde6c019ac179cff34604bcf77c5eb34e93dcc5b`.
- Latest main handoff-doc commit: `353b2877d5b1e80c68adf622e5e534a600e6e144`; main CI run #581 is queued for documentation-only changes.
- PR #2 remains draft/open and must not be merged until the latest Python, frontend and database jobs pass.

- Feature run #589 (run ID `52689581569`, head `1db0da2d0d9bac42d5247357b73591279c0c347b`): Python and frontend jobs passed; PostgreSQL job failed during the new CKAN integration because `PostgresIngestionRepository.finish_fetch_run` was missing. The historical snapshot had this method, but it was not ported to the current repository. Restored the shared bounded-counter finalizer and changed World Bank service to use it too. Commits: `61b1c622aedcfc71d666b0d17adb7a181189d04a`, `5d8b0feda1958b80ee704ba4836bc20632586978`. Fresh CI is required.

## Architecture findings

- Current DDL defines `datasets`, `dataset_versions`, `indicators`, and `observations` in `database/ddl/001_initial_schema.sql` (around lines 776–836).
- `observations.dataset_version_id` is required; each observation must reference an immutable dataset version and raw object.
- The recovered statistics repository expects `datasets.external_code`, `observations.external_key`, `observations.metadata`, and `observation_dimensions`; these were absent from current main. Migration 0013 adds them.
- Existing ingestion contracts live in `src/satory/ingestion/models.py`, `repository.py`, `service.py`, `storage.py`, and `worker.py`. Reuse the current source registry/policy gate; do not create a parallel registry.
- World Bank observations and CKAN catalog packages are wired through the current worker and policy gate. Eurostat, FRED, OECD and UNdata service modules are restored but not yet dispatched by the worker; IMF currently has structure discovery only.

## Next implementation sequence

1. Recheck PR #2 and main CI. Fix any fresh failures; do not merge while red.
2. Confirm the World Bank integration script works under the non-owner worker role and that schema migration 0013 is green.
3. Compare recovered statistical repository/service SQL with migration 0013 and current source-policy/worker contracts. Check remaining providers' data shape and generic persistence mapping.
4. Confirm CKAN catalog persistence/idempotency integration passes; keep its endpoint allowlist restricted to reviewed portals.
5. Extend PostgreSQL integration coverage for null observations, dimension persistence, and observation revisions/supersession.
6. Generalize the service contract and wire Eurostat, FRED, IMF, OECD and UNdata.
7. Add registry bootstrap candidates only with reviewed source terms, storage and retention policies; keep new providers disabled until approval.
8. Update README/operator instructions only after the end-to-end path is runnable.

## Safety and quality constraints

- Never enable a source until its terms, robots/access policy, retention and raw-storage permissions are reviewed.
- Keep secrets out of repository and source metadata; use secret references.
- Preserve raw data and provider metadata where policy allows; record provider, dataset ID, version, retrieval time and content hash.
- Use safe XML parsing; reject unsafe external entities.
- Prefer a small batched essential test suite; separate slow external/integration tests from fast unit tests.
- Do not report the whole application as runnable based only on a frontend build or CI database test. Deployment/authentication and operational readiness remain separate gates.

## Progress reporting

The restored clients and schema extension are a bounded subsystem, not a completed application. Do not invent a whole-program percentage. Report completion per subsystem and state the evidence (commit/CI run) behind each claim.
