# Engineering handoff

Last updated: 2026-12-30 (UTC)
Repository: https://github.com/2vn88br2s8-collab/Satory
Active PR: https://github.com/2vn88br2s8-collab/Satory/pull/2
Feature branch: `feature/reintegrate-global-statistics`
Base branch: `main`

## Current state

- PR #2 restores seven public-data clients: World Bank, Eurostat, FRED, IMF SDMX, OECD, UNdata, and CKAN.
- Six focused test modules were restored; `defusedxml>=0.7.1,<1.0` was added for safe IMF SDMX XML parsing.
- The change is intentionally isolated from `main`; do not merge until CI is green and the integration contract is reviewed.
- Snapshot recovery branch remains preserved: `recovery/statistics-snapshot-2026-12-30`. Do not merge its old history wholesale; selectively port compatible code.
- The CAP parser and RSS/Atom embedded-CAP extraction are on main.

## CI record

- PR run #549 (run ID `52688087593`, merge ref `74058b9b7bb166dc454dfcaf75308a233b74c41c`): frontend 3D globe build passed; PostgreSQL schema/RSS integration passed; Python Ruff failed on two import-order issues.
- Ruff findings: `src/satory/ingestion/cap.py` had an unnecessary blank line between standard-library imports; `tests/test_fred.py` had the `fred_service` import in the wrong group.
- Fix commits:
  - main CAP import: `f81ca69f1451d74bc2b1b9f18ebb29519e34d5c8`
  - feature CAP import: `083ffdfc523c8405d67f03118054677fe70cb85e`
  - feature FRED test imports: `548ad628e937ab613eb34c3f1ab20dccc17fce0f`
- PR run #550 (run ID `52688328725`) started for main push at time of this log; Python, database and frontend jobs were still in progress. Recheck Actions before proceeding.

## Architecture findings

- Current DDL already defines `datasets`, `dataset_versions`, `indicators`, and `observations` in `database/ddl/001_initial_schema.sql` (around lines 776–836).
- `observations.dataset_version_id` is required; each observation must reference an immutable dataset version and raw object.
- `observations` currently has indicator/place/entity/time/value/unit/quality/revision fields. No `observation_dimensions` table was found in the initial DDL.
- Current ingestion contracts live in `src/satory/ingestion/models.py`, `repository.py`, `service.py`, `storage.py`, and `worker.py`. The existing source registry/policy gate should be reused; do not create a parallel registry.
- Statistical client modules alone do not persist data and are not wired into the worker.

## Next implementation sequence

1. Recheck PR #2 and main CI after the import fixes. Fix any fresh failures; do not merge while red.
2. Inspect the restored snapshot's statistical repository/service code and compare each query against current DDL and current source-policy/worker contracts.
3. Implement persistence against existing `datasets`, `dataset_versions`, `indicators`, and `observations`. Add a minimal migration for dimension storage only if required; preserve source/dataset provenance, raw payload hashes, idempotency and immutable revisions.
4. Add PostgreSQL integration coverage using synthetic fixtures: dataset/version creation, repeated ingest idempotency, null observations, dimension persistence, and revision/supersession behavior.
5. Wire one provider end-to-end first (World Bank), then generalize the adapter/service contract and wire Eurostat, FRED, IMF, OECD, UNdata and CKAN.
6. Update README/operator instructions only after the end-to-end path is runnable.

## Safety and quality constraints

- Never enable a source until its terms, robots/access policy, retention and raw-storage permissions are reviewed.
- Keep secrets out of repository and source metadata; use secret references.
- Preserve raw data and provider metadata where policy allows; record provider, dataset ID, version, retrieval time and content hash.
- Use safe XML parsing; reject unsafe external entities.
- Prefer a small batched essential test suite; separate slow external/integration tests from fast unit tests.
- Do not report the whole application as runnable based only on a frontend build or CI database test. Deployment/authentication and operational readiness remain separate gates.

## Progress reporting

The restored clients are a bounded subsystem, not a completed application. Do not invent a whole-program percentage. Report completion per subsystem and state the evidence (commit/CI run) behind each claim.
