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
- Extended `database/ddl/verify_schema.sql` to assert the statistical persistence schema, idempotency indexes, and worker write permissions.
- The change is intentionally isolated from `main`; do not merge until CI is green and persistence compatibility tests pass.
- Snapshot recovery branch remains preserved: `recovery/statistics-snapshot-2026-12-30`. Do not merge its old history wholesale; selectively port compatible code.
- The CAP parser and RSS/Atom embedded-CAP extraction are on main.

## CI record

- PR run #549 (run ID `52688087593`): frontend 3D globe build passed; PostgreSQL schema/RSS integration passed; Python Ruff failed on two import-order issues.
- Main run #550 (run ID `52688328725`) was cancelled after the first import fix; its Python job showed the CAP module-spacing issue still needed correction.
- Corrected CAP module spacing on both main and feature branch. Main latest commit: `b1a6617280d250995b58b5b453ef991490c7e7ae`; feature latest CAP fix: `29738ac6ccb23957a0bf61a6183a1f16fd5c51e2`.
- Corrected the FRED test import grouping on feature branch: `548ad628e937ab613eb34c3f1ab20dccc17fce0f`.
- Main CI run #554 (run ID `52688429303`) was still in progress when logged.
- PR run #557 (run ID `52688520661`) was queued for feature head `37b22d37097ea40f8e329bf90abc0eb254f4e363`; recheck Actions before merge.
- Persistence migration commit: `0a6363b8e00136bea68517f9917a8e293fb07eb4`.
- Statistical schema verification commit: `37b22d37097ea40f8e329bf90abc0eb254f4e363`.

## Architecture findings

- Current DDL defines `datasets`, `dataset_versions`, `indicators`, and `observations` in `database/ddl/001_initial_schema.sql` (around lines 776–836).
- `observations.dataset_version_id` is required; each observation must reference an immutable dataset version and raw object.
- The recovered statistics repository expects `datasets.external_code`, `observations.external_key`, `observations.metadata`, and `observation_dimensions`; these were absent from current main. Migration 0013 adds them.
- Existing ingestion contracts live in `src/satory/ingestion/models.py`, `repository.py`, `service.py`, `storage.py`, and `worker.py`. Reuse the current source registry/policy gate; do not create a parallel registry.
- Statistical client modules alone do not persist data and are not wired into the worker.

## Next implementation sequence

1. Recheck PR #2 and main CI. Fix any fresh failures; do not merge while red.
2. Compare the recovered statistical repository/service SQL with migration 0013 and current source-policy/worker contracts. Check the remaining providers' data shape and generic persistence mapping.
3. Add PostgreSQL integration coverage for dataset/version creation, duplicate snapshot idempotency, null observations, dimension persistence, and observation revisions/supersession.
4. Wire one provider end-to-end first (World Bank), then generalize the service contract and wire Eurostat, FRED, IMF, OECD, UNdata and CKAN.
5. Add registry bootstrap candidates only with reviewed source terms, storage and retention policies; keep new providers disabled until approval.
6. Update README/operator instructions only after the end-to-end path is runnable.

## Safety and quality constraints

- Never enable a source until its terms, robots/access policy, retention and raw-storage permissions are reviewed.
- Keep secrets out of repository and source metadata; use secret references.
- Preserve raw data and provider metadata where policy allows; record provider, dataset ID, version, retrieval time and content hash.
- Use safe XML parsing; reject unsafe external entities.
- Prefer a small batched essential test suite; separate slow external/integration tests from fast unit tests.
- Do not report the whole application as runnable based only on a frontend build or CI database test. Deployment/authentication and operational readiness remain separate gates.

## Progress reporting

The restored clients and schema extension are a bounded subsystem, not a completed application. Do not invent a whole-program percentage. Report completion per subsystem and state the evidence (commit/CI run) behind each claim.
