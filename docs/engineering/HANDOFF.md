# Engineering handoff

Last updated: 2026-12-30 (UTC)
Repository: https://github.com/2vn88br2s8-collab/Satory
Active PR: https://github.com/2vn88br2s8-collab/Satory/pull/2
Feature branch: `feature/reintegrate-global-statistics`
Base branch: `main`

## Current state
- Fixed Eurostat endpoint format mismatch across repository allowlist, scheduler, worker dispatch and service contract: canonical format is `eurostat_jsonstat`.

- PR #2 restores seven public-data clients: World Bank, Eurostat, FRED, IMF SDMX, OECD, UNdata, and CKAN.
- Six focused test modules were restored; `defusedxml>=0.7.1,<1.0` was added for safe IMF SDMX XML parsing.
- Added migration `0013_statistical_dimensions` on the feature branch. It adds provider dataset identifiers, observation idempotency keys and metadata, queryable observation dimensions, and a unique country-place key.
- Restored `statistics_repository.py` and `statistics_service.py` for policy-gated World Bank persistence.
- Provider services for FRED, Eurostat, OECD and UNdata are wired into worker dispatch. Deterministic PostgreSQL integration coverage now includes FRED persistence/idempotency alongside World Bank, Eurostat, CKAN, OECD and UNdata; actual worker-loop dispatch remains source-inspected rather than exercised end to end.
- Restored CKAN catalog repository/service and wired `ckan_catalog_json` endpoints through repository lookup, scheduler and worker.
- Added World Bank JSON support to the current endpoint repository and scheduler, and wired the World Bank service into the worker.
- Added `scripts/verify_statistics_integration.py` and invoked it from `scripts/verify-ingestion-ci.sh`; it checks scheduler eligibility, first persistence, repeated-snapshot idempotency, one dataset/version/observation, and three dimensions. The synthetic endpoint is inserted by the privileged CI seed, not by the worker role.
- Extended `database/ddl/verify_schema.sql` to assert the statistical persistence schema, idempotency indexes, and worker write permissions.
- The change is intentionally isolated from `main`; do not merge until CI is green and persistence compatibility tests pass.
- Snapshot recovery branch remains preserved: `recovery/statistics-snapshot-2026-12-30`. Do not merge its old history wholesale; selectively port compatible code.
- The CAP parser and RSS/Atom embedded-CAP extraction are on main.

## CI record

- Main CI run #587 (run ID `52689524994`, commit `819e6bcd95564a7fed810c57bdfe7d04f120e6c6`) passed.
- Feature run #589 (run ID `52689581569`, head `1db0da2d0d9bac42d5247357b73591279c0c347b`): Python and frontend passed; PostgreSQL failed in CKAN integration because `PostgresIngestionRepository.finish_fetch_run` was missing. Restored the shared bounded-counter finalizer and changed World Bank to use it. Commits: `61b1c622aedcfc71d666b0d17adb7a181189d04a`, `5d8b0feda1958b80ee704ba4836bc20632586978`.
- Feature run #590 (run ID `52691449521`, head `5d8b0feda1958b80ee704ba4836bc20632586978`): all three jobs passed (Python, frontend 3D globe, PostgreSQL). This run verifies the shared fetch-run finalizer fix, but predates Eurostat worker wiring below.
- Eurostat worker wiring and integration coverage landed after #590: allowlisted `eurostat_jsonstat`, scheduler support, worker dispatch, synthetic privileged CI seed, and persistence/idempotency checks for one observation and three dimensions. Commits: `2641cbc680522be5102677c73c50a4607335882a`, `68a6c5251b2fa4da1bbb2a14e3360a2abbd31603`, `dab4b70dbf45ea96d14bf50d05719e2204c08f3a`, `13147acc0f60adbbe861ee66af96edcd108fc48e`, `8c7925a4b219069a334078d875a70841eb107659`.
- Standardized Eurostat/FRED/OECD/UNdata service success finalization through the ingestion repository in commits `b52998ceb12810b7c04fe1e2c5d380a11133a2c8`, `3376b917140a70b6d28b5047ce72473b6910853a`, `145ac3e079d617cbb984c3046775ceed97497fd4`, `5f6fb784627d4416ce39e336d26495e4e809a37b`.
- Latest Eurostat feature head includes the commits listed above plus `b52998ceb12810b7c04fe1e2c5d380a11133a2c8`, `3376b917140a70b6d28b5047ce72473b6910853a`, `145ac3e079d617cbb984c3046775ceed97497fd4`, `5f6fb784627d4416ce39e336d26495e4e809a37b`, and `940ac0df1e5bcd6f3ca3b68648500e82942c0947`. These changes are not covered by #590; a fresh CI run is required before merge.

## Architecture findings

- Current DDL defines `datasets`, `dataset_versions`, `indicators`, and `observations` in `database/ddl/001_initial_schema.sql` (around lines 776–836).
- `observations.dataset_version_id` is required; each observation must reference an immutable dataset version and raw object.
- The recovered statistics repository expects `datasets.external_code`, `observations.external_key`, `observations.metadata`, and `observation_dimensions`; these were absent from current main. Migration 0013 adds them.
- Existing ingestion contracts live in `src/satory/ingestion/models.py`, `repository.py`, `service.py`, `storage.py`, and `worker.py`. Reuse the current source registry/policy gate; do not create a parallel registry.
- World Bank, Eurostat, FRED, OECD and UNdata statistical ingestion plus CKAN catalog ingestion are wired through the current worker and policy gate. The CI verifier exercises deterministic service-level persistence/idempotency for these providers; it does not execute the worker loop itself. IMF currently has structure discovery only.

## Next implementation sequence

1. Recheck PR #2 and main CI. Fix any fresh failures; do not merge while red.
2. Confirm the World Bank integration script works under the non-owner worker role and that schema migration 0013 is green.
3. Compare recovered statistical repository/service SQL with migration 0013 and current source-policy/worker contracts. Check remaining providers' data shape and generic persistence mapping.
4. Confirm CKAN catalog persistence/idempotency integration passes; keep its endpoint allowlist restricted to reviewed portals.
5. Extend PostgreSQL integration coverage for null observations, dimension persistence, and observation revisions/supersession.
6. Wire FRED, IMF data, OECD and UNdata after confirming the generic SDMX/series persistence mapping and provider-specific data semantics.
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

## OECD and UNdata worker dispatch — 30 December 2026

- Added `oecd_sdmx_csv` and `undata_sdmx_csv` to the policy-gated endpoint allowlists in repository and scheduler.
- Wired `OECDIngestionService` and `UNDataIngestionService` into the worker, sharing the existing HTTP client, object store, statistical repository, and ingestion fetch-run lifecycle.
- Both providers remain endpoint-configured: no endpoint is enabled by this change, and each requires explicit dataflow/series selectors in its endpoint config. OECD/UNdata API calls have not been exercised against live services.
- Commits: `a42d203bceebbd38b5c23454d5bf7b284d883f94`, `c968cb5e269cd11ba400b23f9a76be1357f60c35`, `81bb0b114dbf250accd746c6a4c2f5ee26a7dc2d`, `eeffaf1d89dba571d2f5a4d7aa11ecd5d3333174`.
- This wiring slice has not yet received a fresh CI run or PostgreSQL synthetic integration coverage. Do not enable provider endpoints or merge PR #2 until CI and representative endpoint fixtures validate dispatch, persistence, and idempotence.
- Next: add synthetic OECD/UNdata service integration checks (or a batched shared SDMX integration fixture), trigger and verify fresh PR CI, then continue FRED token configuration and IMF data ingestion.

## OECD and UNdata PostgreSQL fixture coverage — 30 December 2026

- Added isolated CI endpoints 127 (OECD SDMX CSV) and 128 (UNdata SDMX CSV), both attached to the approved synthetic CI source and explicit dataflow/series selectors.
- Extended `scripts/verify_statistics_integration.py` with deterministic provider clients and persistence checks for scheduling, one observation plus three dimensions, and duplicate-snapshot suppression for both providers.
- The shared CI script already invokes this integration verifier. The new checks are committed but have not yet been executed by GitHub Actions.
- Commits: `77b6ee8a0ca76e29292e69b4239d1c8c99ee9531`, `b159fdeb970de3e299cee5c96f8914c7d8086c8e`, `f02d01405c7daac70260b0df3002726b2216c43d`.
- Validation limitation: source files have been reviewed, but this environment has not run Python/Ruff/PostgreSQL locally. Await fresh CI before merge or enabling live endpoints.

## SDMX fixture formatting and static checks — 30 December 2026

- Corrected Ruff line-length issues in the new OECD/UNdata PostgreSQL integration fixture. Commit: `8c0d4cf5f5b3ef032bab07a7300879a746057d3d`.
- Re-fetched the verifier and checked all its lines are at most 100 characters; confirmed both endpoint IDs are seeded and both formats appear in repository/scheduler allowlists and worker dispatch.
- This is a source-level inspection only, not a substitute for Ruff, pytest or PostgreSQL execution. Await fresh CI.

## FRED optional-token worker integration — 30 December 2026

- Added optional `Settings.fred_api_token`, populated from `SATORY_FRED_API_TOKEN`; no credential is stored in Git or required to start the worker.
- Added `fred_v2_release_json` to the policy-gated endpoint lookup and scheduler allowlists.
- Wired `FREDIngestionService` and `FREDClient` into worker dispatch. An enabled FRED endpoint without a configured token will fail explicitly at fetch time; all other providers remain independent.
- Commits: `9cfda059e163d7815ac311f214ca9ed96c9f55aa`, `c066a2731f4ab6e6be984fde7d1a414e09600ae3`, `4c6196341d3af41e6bf67ec3135aa22e07745059`, `d90a935c6154b77f6b0578ad44aaf95dbbe4ea9a`.
- Source-level check confirms the setting, both allowlists and worker dispatch are present; no Ruff/pytest/PostgreSQL CI has run for this head. FRED endpoint persistence and token configuration still need CI coverage.


## Current head verification — 30 December 2026

- PR #2 head: `77ec19862ccd142a190b5372867648392d18523a` (checked against GitHub PR metadata).
- GitHub Actions reports no `pull_request` workflow run associated with this exact head. The green run #590 belongs to an earlier commit and does not validate current provider dispatch or the newer OECD/UNdata/FRED changes.
- Worker source inspection confirms dispatch for `eurostat_jsonstat`, `fred_v2_release_json`, `oecd_sdmx_csv`, `undata_sdmx_csv`, `worldbank_json`, and `ckan_catalog_json`; this is not runtime validation.
- Current integration verifier includes deterministic World Bank, Eurostat, FRED, CKAN, OECD and UNdata service-level persistence/idempotency checks. It does not prove the worker's actual dispatch loop. IMF data ingestion remains unimplemented.
- Merge gate remains closed until a fresh Actions run validates this head. Do not claim the current branch is CI-green.


## FRED PostgreSQL persistence fixture — 30 December 2026

- Added synthetic approved CI endpoint `00000000-0000-4000-8000-000000000129` for FRED release 52; no real FRED token or external API call is used by the fixture.
- Extended `scripts/verify_statistics_integration.py` with a deterministic `FREDReleaseResult` client and checks for scheduling, one dataset/version/observation, six dimensions, and duplicate-snapshot suppression.
- Updated the integration success message and verified no lines in the modified verifier exceed 100 characters. Source-level inspection only; Python/Ruff/PostgreSQL have not run on this head.
- Commits: `9f315df6ea31d16a6393606b2fd5b177a820524d`, `3bdb6c97ab6406ecc298544170b6e2df003576bf`, `f8e40096c3988aa9c9c57386505c940b1d7078aa`.
- Next: fresh CI on the current PR head; if Actions still does not trigger, investigate repository Actions permissions. Keep PR draft and do not merge until all jobs pass.


## Worker dispatch contract coverage — 30 December 2026

- Extracted provider routing into `dispatch_source_endpoint` in `src/satory/ingestion/worker.py`; the worker now calls this shared routing function for `fetch_source` jobs.
- Added `tests/test_worker_dispatch.py`: parametrized coverage for all six registered statistical/catalog formats (`eurostat_jsonstat`, `fred_v2_release_json`, `oecd_sdmx_csv`, `undata_sdmx_csv`, `worldbank_json`, `ckan_catalog_json`) plus generic RSS fallback.
- Confirmed `scripts/verify-ingestion-ci.sh` invokes `scripts/verify_statistics_integration.py`, so the FRED PostgreSQL fixture is included in the existing database CI step; no extra CI job is needed.
- Current head: `a9a96d7c6e91de0aab18a2186d095ca2fa353518`. No PR or push workflow run is currently returned for this head. This code is not CI-validated yet.
- Changes in this increment: `fa789fb14a1b052b7ae9d8da5a98420a191efb53`, `a9a96d7c6e91de0aab18a2186d095ca2fa353518`.
- Next: obtain a real Actions run for this exact head; check Python/Ruff, full PostgreSQL integration, and frontend build. Keep PR #2 draft until green.


## IMF SDMX 3.0 data API transport — 30 December 2026

- Important provider distinction confirmed: `sdmxcentral.imf.org/sdmx/v2` is the IMF SDMX Central structure/metadata registry, not the observations data service. IMF's Data Portal publishes observation APIs through the separate `api.imf.org/external/sdmx/3.0` host. Official IMF API page confirms SDMX 2.1 and 3.0 availability; its Swagger access currently asks users to sign in with a beta portal account.
- Added `src/satory/imf_data.py`: bounded, DNS-pinned SDMX 3.0 data request client, selector validation, redirect rejection, retry classification, JSON message shape checks, and raw payload preservation.
- Added `tests/test_imf_data.py`: parser shape, URL/query construction, invalid selector, response-size cap and redirect tests.
- This is a transport/parser foundation only. It does NOT yet normalize SDMX observations into Satory's canonical dimensional model, persist snapshots, or dispatch IMF jobs in the worker. Do not enable a production IMF endpoint yet.
- Current IMF observation endpoint/auth/availability still needs verification against a live official API session; official portal docs reference Swagger sign-in. No real credentials were used.
- Commits: `b91175c3d9513ef56fb6f7ba0a98cbc53253c097`, `427b7afbef295989223513b5b9d409c8541a181f`, `82a8a170f3e3fb9d9299dbc8bee934db4da257d6`, `d54a8daf8e66f9ee89847620b68034e62243f3f0`.
- No CI validation claimed. Next: obtain a representative IMF SDMX 3.0 data response/schema, implement dimension-aware normalization + persistence fixtures, then wire a policy-approved worker format and verify with CI.


## IMF SDMX 3.0 observation normalization — 30 December 2026

- Added `src/satory/imf_normalizer.py` and `tests/test_imf_normalizer.py`.
- The normalizer resolves indexed dimension values using the response structure, validates global dimension key positions and structure references, and supports dataset-, series- and observation-level dimensions. It emits one canonical row per observation measure, preserving null observations and measure identifiers.
- Dataset-, series- and observation-level attributes are decoded separately and combined without losing their original level. Dimension-group attributes are matched to observations through partial dimension-index keys; the raw group mapping is retained for audit.
- Focused tests cover hierarchical time-series data, flat multidimensional observations, multiple measures, null values, attribute levels, out-of-range indexes and invalid structure references.
- Known limits: annotation indexes are not expanded; no IMF normalized observation is persisted yet; worker dispatch is not wired. The raw SDMX message remains preserved by the transport result.
- This implementation follows the SDMX JSON data-message field guide and IMF Data Portal usage examples: https://docs.sdmx.org/latest/json/data_message/1_field_guide/ and https://cloud.r-project.org/web/packages/imf.data/vignettes/getting-started.html. The IMF-specific response still needs a live official fixture before production enablement.
- Commits: `44f833a3b1ee7938a52f3f7c1cf2239f6a701665`, `edebab0b66b2337e8899d7e494eecbd7f8dd61b9`, `43a8c4f19930131ae9ef57f53f842e5ddd63182e`, `2ac05a4a9e98351008a5f5d4060e1d95f410073d`.
- Static source inspection: both new files have no lines over 100 characters. Tests have been authored but not executed; no CI run is associated with the current feature head. Keep PR #2 draft and do not merge.
- Next: validate annotation handling against an official IMF response, add canonical statistics persistence with a batched PostgreSQL fixture, then worker dispatch and full CI.


## IMF normalizer follow-up — 30 December 2026

- Corrected SDMX coded-attribute default handling: a component's declared default is already a semantic value, not an index into its values array. Added a regression assertion for this case.
- Rechecked both new normalizer files: no source lines exceed 100 characters. This is static inspection only; Ruff and pytest have not been executed.
- Latest feature head before this handoff update: `33cc2da8674a4330abd096c985f5a3fd4d68a818`. GitHub Actions returned no `pull_request` or `push` workflow run for the prior handoff head; verify again after this commit. Keep PR #2 draft.
- Follow-up commits: `cbe48bd0b210e01bc18f32958749e7d83fdb4864`, `33cc2da8674a4330abd096c985f5a3fd4d68a818`.


## IMF dimension-group resolution and stricter SDMX validation — 30 December 2026

- Implemented relationship-aware dimension-group attribute resolution: partial dimension-index keys are matched against each observation's complete index map, and decoded values are attached to the matching observation while raw group mappings remain available for audit.
- Tightened validation for non-negative/global dimension key positions, ASCII numeric indexes, malformed dimension-group keys, and explicitly empty measure definitions. Attribute defaults are applied as semantic values rather than misread as indexes.
- Added regression coverage for dimension-group attributes, coded-attribute defaults, multiple measures, flat/series layouts, null observations, malformed indexes and empty measure structures.
- Static source inspection: both normalizer files have no lines over 100 characters. No pytest/Ruff execution is claimed.
- Latest feature head: `b3e8457e8952b90fe643d05b3e1bbd780eb4272e`. GitHub Actions returned no `pull_request` or `push` run for this exact head. PR #2 remains draft; do not merge.
- Commits: `72bf88f9a0dc1edc5fb32a6b87ffa71ac3f213b8`, `e544626a6a9b1ce8ececa2898902a5a14d3f4757`, `c6910075a507f549b57a445bb054b423a2552824`, `2cd0771f7f0f1f8b424bf3aedde53fdfa033e444`, `b3e8457e8952b90fe643d05b3e1bbd780eb4272e`.
- Next: expand annotation indexes, map normalized observations into the existing canonical statistics repository, add synthetic PostgreSQL persistence/idempotency coverage, then wire worker dispatch and obtain a full CI run. Keep the IMF endpoint disabled until a representative official IMF response is validated.


## IMF canonical statistics persistence and worker integration — 30 December 2026

- Added `src/satory/imf_service.py`: loads an explicitly configured agency/dataflow/series selector, fetches the IMF SDMX 3.0 response, normalizes it, adapts it to the existing dimensional statistics record shape, stores the original JSON payload, persists through the existing policy-gated `PostgresStatisticsRepository.persist_undata_result` path, and finalizes the fetch run.
- IMF dataset versions now use the agency-qualified external code (for example `IMF.STA:IFS`), IMF publisher/JSON media type/format metadata, and the same immutable content-hash duplicate suppression as the existing SDMX/FRED path. Each normalized measure is represented as an explicit `IMF_MEASURE` dimension so multiple measures with the same other dimensions do not collapse under observation idempotency.
- Added `imf_sdmx3_json` to endpoint repository and scheduler allowlists; wired `IMFIngestionService` into worker dispatch and added dispatch coverage.
- Added a synthetic IMF endpoint to the privileged CI seed and extended `scripts/verify_statistics_integration.py` to check endpoint resolution/scheduling, first persistence, duplicate-snapshot suppression, and dataset/version/observation/dimension counts (five dimensions for the fixture).
- Added `tests/test_imf_service.py` for the shared-model adapter, monthly period bounds, measure identity and endpoint format rejection. Existing normalizer tests cover hierarchical/flat messages and attribute handling.
- Static inspection: Python source files touched in this increment have no lines over 100 characters. Tests and PostgreSQL integration have been authored but have not been executed in this environment. Do not report them as passing.
- Latest feature head before this handoff update: `1239fbbae0cd749b13c8442e6c1d6dcfdcd288a9`. A fresh Actions run is still required before merge. PR #2 remains draft. IMF production use remains gated on validation against a representative official IMF response and successful full CI.
- Key commits: `5cbcfd3baadcee07edc7eda4cd033b3f4f8f93e3`, `5a034f459c0686cc3cd119b384358ab24cf90c7a`, `5c7be14e00a6ba799d136b13fa6cc6076e0b9596`, `b724c86301cf5c49ea76aa49dee8ec70d8b2c24e`, `3a41fec790c8a74a4900abd28e067b6e635811f5`, `0f291d5825a4e93a51ad1a1854ce1a5bc0ab50d2`, `afdb459cce97ab7e638d1ebf43bb73f5c5c29b57`, `64284eb5a0513adb8ef3d3481516cd5935016c81`, `16e830ead7ef000d3109afbcc4d0ca8411dd0948`, `edbf6056fc6963560ba4a7889898fe116697ddaf`, `0db7a5107f305a15f1b5268eab920230bf0a24ab`, `28aeb6ee258388ff0f2fc365842cdb8b4a05cd38`, `6a700259fb700a9829c249068bb7b2200adfed33`, `811b3bece68faece416f8419fbc5352a18cadbf4`, `1239fbbae0cd749b13c8442e6c1d6dcfdcd288a9`.
- Next: verify the adapter and integration fixture with Python/PostgreSQL CI, validate a real official IMF data message (including dimension-group/annotation semantics), then resolve remaining schema edge cases before enabling production IMF endpoints.


## IMF multi-measure and unit semantics follow-up — 30 December 2026

- Extended the synthetic PostgreSQL integration fixture to return two observation measures for the same dimensional key. The persistence assertion now expects two observations and ten dimension rows, proving the explicit `IMF_MEASURE` dimension keeps both measures distinct under the shared external-key deduplication.
- Removed `UNIT_MULT` as a fallback for the stored unit label; it is a scale multiplier, not a unit. IMF unit mapping now uses `UNIT_MEASURE` or `UNIT` only.
- The latest feature head before this handoff update is `1c1657ef29ed7fbed83d223cc22365c8bfb6d43c`. Static line-length review is clean for the updated service and integration script. No Python or PostgreSQL test execution is claimed. No current-head GitHub Actions run is available; PR #2 stays draft.
- Commits: `b0b0956218ff0a21e60420689bf9642c88d777ea`, `1c1657ef29ed7fbed83d223cc22365c8bfb6d43c`.



## IMF SDMX annotation index preservation — 30 December 2026

- Implemented SDMX annotation reference decoding against the shared `data.annotations` table, with bounds/type validation. Annotation metadata is now resolved at structure, component, component-value, dataset, series, and observation levels.
- Extended `IMFObservation` to carry the resolved annotation groups. The IMF service serializes per-observation annotation provenance into `IMF_ANNOTATIONS_JSON` so the shared statistics repository persists it alongside the observation attributes; the original raw IMF message remains stored unchanged.
- Added focused normalizer tests for every supported annotation level and invalid annotation references, plus a service-adapter test proving annotations survive into persisted observation attributes.
- Static source inspection: the four touched Python files have no lines over 100 characters. Tests have been authored but have NOT been executed; no fresh GitHub Actions run is yet confirmed. This is not live-response validation.
- The implementation follows the current SDMX JSON data-message field guide: https://docs.sdmx.org/latest/json/data_message/1_field_guide/ and annotation index guidance: https://docs.sdmx.org/latest/json/data_message/3_handling_indexes/. IMF-specific production response shape and semantics still require a representative official IMF fixture.
- Commits: `324e3ba155cbe60e6b486ba186a2290fb47d0804`, `2ed6c399ffb9955c40b2eac3254c942788d8870e`, `82e09ae1c0df8f619bbcba499e72af5187da8f08`, `d11a88e9d8cbad09fc35525dd1c4eb4dd6043b0a`, `1a828478630e17296f084ee91128fe5bcc93eb59`, `276e7bb607a71d705eab501687cbfa0987db4d22`.
- Next: verify the annotation payload against an official IMF SDMX 3.0 data response, run the focused IMF tests plus the batched full CI suite, and fix any runtime/schema mismatches. Keep PR #2 draft and IMF production endpoints disabled until those gates pass.



## IMF annotation-table nullability and current validation checkpoint — 30 December 2026

- Made the optional top-level SDMX `data.annotations` table accept both omission and explicit `null`; invalid non-array values and invalid annotation indexes still fail closed.
- Latest feature head: `3ac814d45f5146c0faf9e949c3405639ef64b01f`. No `pull_request` or `push` Actions runs and no commit status checks are currently returned for this exact head. The only green feature CI run remains #590 on an earlier revision.
- All annotation changes and handoff updates are pushed to the feature branch. Four touched Python files passed a static line-length check (<=100 characters); no Ruff, pytest, or PostgreSQL execution is claimed.
- PR #2 remains draft and must not be merged until a fresh complete CI run passes and an official IMF SDMX response validates the response shape.


## CI trigger investigation — 30 December 2026

- Confirmed `.github/workflows/ci.yml` is active and declares `pull_request` plus `push: branches: [main]`; the workflow definition itself is not disabled or missing the PR trigger.
- GitHub Actions run #590 is still tied to the old feature commit `5d8b0feda1958b80ee704ba4836bc20632586978`; it does not validate current head. The Actions runs API returns no run for the latest feature commit.
- Likely cause: repository-content commits made through the connected GitHub integration may be authenticated by a token whose generated events do not recursively trigger workflows. GitHub documents that events caused by `GITHUB_TOKEN` do not start new runs except `workflow_dispatch` and `repository_dispatch`. This is a likely explanation, not a verified token-type diagnosis.
- Current CI YAML does not declare `workflow_dispatch`, and the available GitHub connection exposes no workflow-dispatch action. Do not close/reopen the PR merely to force a run. A maintainer with write access must trigger a run through an approved mechanism (manual dispatch after enabling it on the default branch, or a suitable GitHub App/PAT workflow-trigger token).
- PR #2 remains draft. Latest code has only static line-length inspection; no Ruff, pytest, frontend build or PostgreSQL execution is claimed.
- Reference: https://docs.github.com/en/actions/concepts/security/github_token

## Manual CI recovery path — 30 December 2026

- Added `workflow_dispatch` to the default-branch `.github/workflows/ci.yml` at main commit `7b1d9703f508ba192527782e2d33757148b8c76a`. Existing `pull_request` and `push` triggers are unchanged.
- This enables a maintainer to manually run the existing three-job CI workflow against `feature/reintegrate-global-statistics` from GitHub Actions → CI → Run workflow → select the feature branch. The connected GitHub integration exposes no workflow-dispatch action, so the manual run cannot be started from this session.
- After a run is started, verify all Python, frontend and PostgreSQL jobs against the exact feature head before merging PR #2. The latest code changes remain unvalidated by execution.
- Main-branch workflow change is committed and pushed; the feature branch handoff log records the operational recovery step.

## IMF series-annotation helper regression — 30 December 2026

- Code review of the latest IMF normalizer found a runtime defect: the hierarchical-series path passed `current_series_annotations` to the nested observation helper, but the helper signature did not accept that keyword. This would raise `TypeError` for series-shaped SDMX messages.
- Fixed the helper signature to accept the decoded annotation tuple (defaulting to empty for flat observations). Existing hierarchical annotation regression coverage exercises this path.
- Fix commit: `1be9072489396ead5d62d1750ac058133d34e428`.
- No local pytest/Ruff run is available, and GitHub Actions returned no `pull_request` or `workflow_dispatch` run for the fix commit. Do not describe the fix as runtime-tested.
- IMF API research reconfirmed the official IMF page advertises SDMX 2.1/3.0 but requires a beta-portal account for Swagger exploration. No representative official data response has yet been validated. Sources: https://data.imf.org/en/Resource-Pages/IMF-API and https://portal.api.imf.org/apis.
- PR #2 remains draft. Next: obtain a fresh CI run on the latest feature head, then validate a real official IMF SDMX 3.0 response before enabling IMF endpoints.


## IMF SDMX period compatibility — 30 December 2026

- Review against IMF SDMX examples identified a period-label mismatch. IMF/SDMX sources use annual `YYYY`, quarterly `YYYY-Qn`, and monthly `YYYY-Mn`; the client previously accepted only `YYYY-A...`, `YYYY-Qn`, and zero-padded `YYYY-M01` style labels. This caused valid annual/monthly query filters to be rejected and period bounds to remain null.
- `src/satory/imf_data.py` now validates standard annual, quarterly, monthly (`M1` and `M01`), ISO month and daily labels. Range comparisons use chronological tuples rather than lexical string comparison (which misorders `M2` and `M12`).
- `src/satory/imf_service.py` now converts annual, quarterly, monthly and daily labels into inclusive date bounds.
- Added regression tests for standard labels, leap day, and chronological monthly range ordering.
- Evidence: IMF documentation examples specify annual `2016`, quarterly `2016-Q1`, monthly `2016-M1`, daily `2016-01-01`; an IMF SDMX 3.0 example uses `startPeriod=2020`. Sources: https://www-ics.imf.org/Public/PDF/Global%20SDMX%20Submissions%20-%20How%20to.pdf and https://bd-econ.com/imfapi3.html.
- Latest test-code commit: `b55f47d7fdd925260ce1fe4725c0a829b43dd704`. Tests were authored but not executed. No current-head CI run has been observed.
- PR #2 remains draft. Continue to hold merge and production enablement pending fresh CI and official IMF response validation.


## IMF SDMX period regex correction — 30 December 2026

- A follow-up source review found the period patterns in the prior implementation had doubled backslashes inside raw regex strings. This meant annual/monthly/quarterly/daily labels were not actually matching, despite the intended formats and tests being present.
- Corrected the raw regexes in `src/satory/imf_data.py` and `src/satory/imf_service.py` to use single regex escapes (`\d`), restoring the intended period parsing and date-bound conversion.
- Commits: `169aceef8f0d1184416f294de8dee5000fd4ddfa` (client) and `cf450b755469466de9d125409d5c75ed3757923c` (service).
- Existing tests cover annual, quarterly, monthly, ISO-month and daily labels, monthly ordering, and leap-day conversion. They have not been executed; this is a source-review correction, not a test-pass claim.
- Current PR #2 remains draft. The connected GitHub integration exposes no workflow-dispatch action, and no current-head CI run has been observed. Run full Python, frontend and PostgreSQL CI against the latest feature head before merge; official IMF response validation remains required before enabling production IMF endpoints.

## Current branch and merge-readiness checkpoint — 30 December 2026

- Rechecked IMF period client/service and focused tests at feature head `825a1e2de23ae95bc42d71fcbd4ed7817bb43543`. The annual, quarterly, monthly (including M1/M01), ISO-month, daily, leap-day and month-ordering cases are present. This was source inspection only; tests were not executed.
- GitHub reports PR #2 open and Draft, with `mergeable=false`. The feature branch is 165 commits ahead and 16 behind `main`; current PR metadata still has an older validation summary. Do not merge or attempt a blind branch sync. First inspect the 16 base-only commits and determine whether the mergeability result represents conflicts; then reconcile deliberately.
- No `pull_request`, `push` or `workflow_dispatch` Actions run is associated with feature head `825a1e2de23ae95bc42d71fcbd4ed7817bb43543`. The latest complete green feature run remains #590 on an older revision; it does not validate this head.
- Official IMF API documentation confirms SDMX 2.1/3.0 APIs but requires a beta-portal account for Swagger exploration. No representative official observation response was obtained, so IMF response-shape/annotation compatibility remains unverified. Source: https://data.imf.org/en/Resource-Pages/IMF-API.
- Next gates: inspect and safely reconcile the 16-commit base drift; obtain a fresh complete CI run on the resulting exact head; validate a representative official IMF SDMX 3.0 response before enabling production IMF endpoints. Keep PR #2 Draft.

## Main-branch reconciliation — 30 December 2026

- Compared the 16 commits present on `main` but absent from the prior feature base. They touch only `.github/workflows/ci.yml`, `docs/engineering/HANDOFF.md`, `src/satory/ingestion/cap.py`, and `src/satory/ingestion/geojson.py`.
- Confirmed feature-branch `cap.py` and `geojson.py` are byte-for-byte identical to `main`; the only functional workflow difference was `workflow_dispatch`, now added to the feature branch. The more complete feature handoff was retained as the resolution of the add/add documentation divergence.
- This resolves the known content divergence without force-pushing or dropping feature commits. The branch still needs a two-parent merge commit with current `main`; recheck GitHub mergeability and PR diff after that commit.
- Latest feature changes and handoff are committed; no test execution or CI pass is implied by this source-level reconciliation.

## Main sync completed — 30 December 2026

- Reconciled feature branch with current `main` using a two-parent merge commit: `a7b1523a51e177caa0c6540649b6c25c5c2bbe8e` (first parent feature, second parent main `7b1d9703f508ba192527782e2d33757148b8c76a`). No force push was used.
- Confirmed `cap.py` and `geojson.py` already matched main; added `workflow_dispatch` to feature CI and retained the more complete feature handoff log to resolve the documentation add/add divergence.
- GitHub compare now reports 169 commits ahead / 0 behind; PR #2 is open, Draft and `mergeable=true`. PR body is updated to the exact head.
- No Actions run is associated with the merge head. The GitHub connection exposes no workflow-dispatch action, so a maintainer must start Actions → CI → Run workflow on this feature branch. Do not claim CI is green.

## IMF SDMX annotation semantics correction — 30 December 2026

- Rechecked the official SDMX-JSON data-message field guide. The annotation lookup table is stored on each `data.structures[]` object; component, component-value, dataset, series and observation annotation fields contain indexes into that structure-local table. The prior normalizer incorrectly looked for a top-level `data.annotations` table and treated `structure.annotations` as index references.
- Corrected the normalizer to validate and preserve the structure-local annotation table, then resolve references from components, component values, datasets, series and observations against it. Updated normalizer and service fixtures to the documented shape.
- Removed an overly restrictive observation-attribute slot check. SDMX allows an arbitrary number of trailing annotation indexes after all observation attribute slots; the old check incorrectly rejected a valid observation with multiple attributes and fewer annotations than attributes. Added a two-attribute/one-annotation regression fixture.
- Fixed the regression fixture to use Python `None` for a missing attribute value.
- Static verification: re-fetched all three touched Python files; no lines exceed 100 characters; confirmed no JSON `null` token remains in Python tests. No pytest/Ruff/PostgreSQL execution is claimed.
- Latest feature head: `45321a6c4f2b67731151c27486eabd553acfe2dd`. No `pull_request`, `push` or `workflow_dispatch` Actions run is associated with this exact head. PR #2 remains Draft and mergeable.
- Reference: https://docs.sdmx.org/latest/json/data_message/1_field_guide/ (structure annotations at lines 418–455; observation attribute and annotation slots at lines 869–871 and nearby observation details).
- Next: run focused IMF tests and the batched full CI suite on this exact head; add an official IMF SDMX 3.0 response fixture before enabling production ingestion. Keep PR #2 Draft.

## IMF dimension-group annotation support and CI lint recovery — 30 December 2026

- Inspected the latest CI run #597 for feature head `7e602871bff5ac9251b6379246c99fe7bf2226f2`. PostgreSQL integration and frontend 3D-globe build passed; Python stopped at Ruff before pytest. Ruff reported 27 `B023` findings because the nested observation decoder closed over variables from the dataset loop.
- Bound the per-dataset values explicitly in the nested helper signature to remove late-binding/loop-closure ambiguity. The helper remains invoked once per dataset and receives the current series annotations explicitly.
- Rechecked the official SDMX-JSON field guide: `dimensionGroupAttributes` arrays contain attribute values first and trailing annotation indexes last; when annotations exist, all attribute slots must be included. The indexes resolve against the current structure's annotation table. Source: https://docs.sdmx.org/latest/json/data_message/1_field_guide/ (sections “dataSet” and “dimensionGroupAttributes”, lines 867–871 and 951–971).
- Added resolution of dimension-group annotation indexes, exposed them on `IMFObservation`, and included them in the persisted `IMF_ANNOTATIONS_JSON` payload. Added a regression test for one dimension-group attribute plus one trailing annotation index.
- The decoder also handles annotation-only dimension-group entries when the structure has no dimension-group attribute definitions.
- Changes committed to `feature/reintegrate-global-statistics`: `b9a3313` (normalizer/lint), `326b669` (test), `2d0616f` (persistence), `4a161e3` (annotation-only handling). Current branch head after this handoff update must be rechecked before reporting.
- Static source check: re-fetched the normalizer, service and test files; no lines exceed 100 characters. No local Ruff, pytest or PostgreSQL execution is claimed. CI #597 remains a failed run until a fresh run validates the fixes.
- PR #2 remains Draft. Next: verify fresh CI on the exact new head, inspect any remaining lint/test failures, then validate a representative official IMF SDMX 3.0 observation response before enabling production ingestion.

## IMF dimension-group annotation and Ruff CI follow-up — 30 December 2026

- CI #597 on head `7e602871bff5ac9251b6379246c99fe7bf2226f2`: PostgreSQL and frontend passed; Python Ruff failed with 27 B023 findings in the nested IMF observation decoder; pytest was skipped.
- CI #600 on head `e08cb6f2607241ccd98024f39042e77567184ca7`: frontend passed; Python Ruff still reported one B023 closure capture in a lambda plus four I001 import-format findings; pytest was skipped and database job was cancelled by a newer run.
- CI #601 was cancelled after a newer commit arrived.
- Fixed the remaining closure issue by sorting dimension definitions outside the nested decoder and binding the sorted list as a per-dataset default. Reordered the worker import and normalized blank-line spacing in the three affected test modules.
- Implemented SDMX dimension-group annotation decoding. Per the official field guide, `dimensionGroupAttributes` values contain attribute slots followed by annotation indexes; indexes reference the current structure's annotation table. Added normalization, persistence in `IMF_ANNOTATIONS_JSON`, and regression coverage for both attribute-plus-annotation and annotation-only dimension groups.
- Official reference: https://docs.sdmx.org/latest/json/data_message/1_field_guide/ (dimensionGroupAttributes, lines 951–971).
- Latest code head before this handoff update: `b785c3846bc41f2e6943987344f6da9c39bacdfc`. CI #602 was queued/running on that head; no result was available at the time of this note. The handoff-only commit will cause CI to run again on the new exact head.
- Static source check: modified normalizer, service and test files contain no lines longer than 100 characters. No local Ruff, pytest or PostgreSQL execution is claimed.
- PR #2 remains open, Draft and mergeable. Do not merge or enable production IMF endpoints until fresh full CI passes and a representative official IMF SDMX 3.0 response is validated.

## Final worker import lint correction — 30 December 2026

- CI #603 on head `87c726787625c4cc49f6a2ca0cfc47acff8ea941`: database and frontend passed; Python failed before pytest on one Ruff I001 import-order issue in `src/satory/ingestion/worker.py`.
- Ruff specified that `satory.imf_service` must be ordered between the FRED service and `satory.ingestion.article_fetcher`, not after `satory.ingestion.service`. Corrected the import order without changing runtime behavior.
- Fix committed as `1510c47a49e2407cd4ab3d078b590ad0d809c891`. Fresh CI on the new exact head is required; no Python test pass is claimed yet.
- PR #2 remains Draft. Continue only after the new Python lint/test and PostgreSQL/frontend jobs complete.

## 3D globe: industry, mineral resources and economic zones — 30 December 2026

- Added independent Cesium toggles for industrial facilities, critical mineral resources and special economic zones.
- Industrial facilities: OpenStreetMap Overpass queries the visible viewport only at regional zoom (maximum 18 degrees); two public Overpass instances are tried sequentially. Query covers industrial facility tags, works, petroleum wells and power plants. Ways/relations are represented by centre points; OSM coverage varies by country.
- Mineral resources: USGS global critical-minerals FeatureServer point layer. Selected mines, deposits, districts and regions across 22 mineral groups; source information is largely 2017-era and locations may be approximate. Not a complete current inventory.
- Economic zones: World Bank Global SEZ FeatureServer point layer, 586 researched zones in the 2021 dataset. World Bank describes this as a subset of an estimated 3,500–4,000 global zones. Point geometry, not legal boundaries.
- Added per-layer status/error feedback, attribution and README/catalog notes on data provenance and coverage.
- Sources: https://wiki.openstreetmap.org/wiki/Overpass_API ; https://www.usgs.gov/data/global-distribution-selected-mines-deposits-and-districts-critical-minerals ; https://datacatalog.worldbank.org/search/dataset/0037742/special-economic-zones-sez ; https://sustainablefinance.ox.ac.uk/research/spatial-finance/geoasset-databases/ ; https://api.globalenergymonitor.org/openapi.json .
- Source changes are authored but not yet browser/CORS tested or CI-verified. Next: frontend build and full CI on exact new head; test Overpass and both ArcGIS GeoJSON endpoints, then move requests behind cached Satory ingestion/API before production.

## 3D globe: government institutions and Wikimapia-like places — 30 December 2026

- Added separate Cesium layers for government institutions and places/landmarks.
- Government layer queries OSM Overpass for `office=government`, `government=*`, government buildings, town halls, courts, police/fire stations and embassies/consulates.
- Places layer queries OSM Overpass for tourism attractions/museums/viewpoints, historic objects, libraries/theatres/community venues, parks/gardens/nature reserves, selected natural landmarks, airports and railway stations.
- Both layers are viewport-bounded and require regional zoom (government max 8 degrees, places max 3 degrees to bound broad POI query sizes). Two public Overpass instances are tried sequentially; requests abort on layer-off or newer view.
- Features retain OSM type/id/source URL and expose available name, description, Wikidata ID, website, opening hours and address in GeoJSON properties. Ways/relations are represented by centre points in this prototype.
- Wikidata SPARQL is catalogued as entity enrichment. Wikimapia API supports bbox place search and geometry/descriptions/categories, but official docs say free access is non-commercial with attribution and requires an API key. Do not enable until current licence and commercial-use eligibility are reviewed; API key must remain server-side.
- Sources: https://wiki.openstreetmap.org/wiki/Tag:office%3Dgovernment ; https://wiki.openstreetmap.org/wiki/Tag:building%3Dgovernment ; https://query.wikidata.org/ ; https://wikimapia.org/api .
- No browser/CORS or CI pass claimed yet. Next: check exact latest CI, test both new Overpass queries and feature detail display, then add cached backend/geometry-preserving ingestion and national official registries.

## Global telephone directory layer — 30 December 2026

- Added a dedicated Cesium toggle, "Телефонные справочники мира".
- Frontend Overpass query loads named OSM objects with `phone` or `contact:phone` in a small regional viewport (maximum 1.5 degrees). The converter filters to public POI categories (amenity/shop/office/tourism/healthcare/craft/public transport/government/diplomatic/industrial/power/airport/railway) and excludes residential building tags.
- GeoJSON feature details preserve `phone`, `contact_phone`, fax, name, address, category, OSM ID and source URL. Raw phone text is preserved; no guessed country code or silent reformatting.
- Privacy scope: public organization/business/public-service POIs only. Do not ingest private residential subscriber listings or personal phone numbers. Non-commercial status does not waive privacy or source licence requirements.
- Sources researched: OSM phone/contact:phone guidance; Wikidata P1329 (phone number) and WDQS data-access guidance. P1329 is a complementary enrichment source, not a complete phone book; only import organization/facility records with references. For bulk data use dumps or bounded cached backend jobs, not unbounded WDQS queries.
- Catalogued country-by-country official sources: government/municipal directories, public business registers, regulator/emergency-service directories, hospitals/schools/universities and utilities. No universal global official directory API was found.
- Production gate: move Overpass requests behind cached backend/self-hosted regional extracts; create country/provider registry; retain source URL, licence, country, retrieval/update timestamps, raw number, extension and source ID; normalize to E.164 only with reliable country context.
- Browser/CORS and CI not yet verified for this commit. Existing PR #2 remains Draft until exact-head CI and full browser validation pass.
- References: https://wiki.openstreetmap.org/wiki/Key:phone ; https://wiki.openstreetmap.org/wiki/Key:contact:* ; https://www.wikidata.org/wiki/Property:P1329 ; https://www.wikidata.org/wiki/Help:Data_access .


### Personal phone numbers: conditional lawful inclusion (updated 30 December 2026)

- Scope decision: do not blanket-ban personal numbers, but do not bulk-harvest them merely because a webpage is public. Satory may include individually published numbers only when a valid jurisdiction-specific legal basis and source reuse rights are documented (e.g. opt-in consent expressly covering this directory/purpose, or a statutory public-register disclosure rule permitting downstream reuse).
- Separate person records from POI/organization records. Never infer home addresses/coordinates or associate a personal number with a dwelling.
- Mandatory admission metadata: subject type; source URL/record ID; jurisdiction; source licence/terms; collection timestamp; lawful-basis code; consent evidence reference or exact statutory clause; purpose; permitted display/reuse scope; review/expiry date; notice status; rights/withdrawal state.
- Implement access/correction/deletion/objection and consent withdrawal; promptly suppress removed records and retain only a minimal anti-reimport suppression token. Restrict consent evidence and audit access.
- Exclude leaked/breached data, private subscriber lists, scraped contact books, messaging apps, and social/profile numbers absent an explicit reuse grant and valid legal basis. Additional safeguards for minors; do not ingest their personal numbers absent legally valid guardian authorization and necessity.
- Ukraine law reference check: Law 2297-VI regulates processing and dissemination of personal data; dissemination generally requires consent unless a statutory exception applies. Law 2939-VI permits reuse of open-data personal information only in specified cases (anonymisation, consent, publication required by law, or access restriction prohibited by law). GDPR Articles 5–6 require purpose limitation, minimisation and a lawful basis. Non-commercial status alone is not a lawful basis.
- Official references: https://zakon.rada.gov.ua/laws/show/2297-17#Text ; https://zakon.rada.gov.ua/laws/show/2939-17#Text ; https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng/ ; https://wiki.openstreetmap.org/wiki/Mapping_private_information ; https://osmfoundation.org/wiki/Terms_of_Use .
- Engineering gate: implement and test source-level basis validation, consent/notice evidence, withdrawal/takedown and anti-reimport before enabling any personal-directory adapter. Current live layer remains public organization/business/public-service POIs only; no personal-number bulk source is activated.


## OSM address metadata fix and exact-head CI recovery — 30 December 2026

- CI #616 on feature head `df02342be7935cfd3f886e23c3631ec01e8ea33f`: frontend build passed; Python failed at Ruff I001 in `src/satory/ingestion/worker.py` before pytest; PostgreSQL was still running at the time of inspection. This run does not validate subsequent commits.
- Fixed the OSM address formatter in `frontend/src/main.ts`: the converter exposes normalized `addr_street`/`addr_housenumber`/`addr_city` properties, but the formatter previously looked for raw `addr:*` keys and therefore rendered empty addresses. The converter now preserves `addr:place`, postcode, country and `addr:full`, and composes a fallback address from normalized values without guessing missing parts.
- Corrected the worker import order exactly as Ruff requested; no runtime behavior changed.
- OSM address tag semantics cross-checked against the OSM Wiki: `addr:street`, `addr:housenumber`, `addr:place`, `addr:city`, `addr:postcode` and `addr:country` are separate address components. References: https://wiki.openstreetmap.org/wiki/Key:addr:street ; https://wiki.openstreetmap.org/wiki/Key:addr:housenumber ; https://wiki.openstreetmap.org/wiki/Key:addr:city ; https://wiki.openstreetmap.org/wiki/Address .
- Commits: address fix `4bb1a01335c260a2102eeb6f828cc28efe7cdbd2`; Ruff import correction `d6effab1e1ab325c3239e54601ef69c1366ee4ec`. Fresh exact-head CI required; no tests are claimed on these commits. Browser/CORS validation and representative official IMF SDMX 3.0 response validation remain outstanding. PR #2 remains Draft.


## Telephone-directory viewport refresh — 30 December 2026

- Found that the telephone-directory layer loaded on toggle but was omitted from the camera `moveEnd` refresh list, leaving results tied to the first viewport. Added it to the same bounded Overpass refresh path used by government and places layers. Turning the globe now refreshes public telephone POIs for the visible region; the existing 1.5° zoom cap and abort-on-new-view behavior remain in force.
- Commit: `6c86180dbf57b89a19bad40d37de6c9ebbd74ff1`. This change requires a fresh frontend/CI run; no browser interaction test is claimed.
- CI #619 on the prior head had Python and frontend jobs passing; PostgreSQL was still running when checked. It does not validate this new commit.


## Globe layer stale-data guard — 30 December 2026

- Fixed a viewport edge case in the industrial, government, places and telephone-directory layers. Previously, zooming out beyond a layer's supported bounding-box size left the last regional results visible and could leave an older request in flight.
- When the view exceeds the layer's configured limit, the frontend now aborts the in-flight Overpass request, invalidates its request ID, clears the cached bbox and removes the previous data source. The user sees the existing zoom-in guidance instead of stale regional points.
- CI #621 completed successfully on the previous head: Python, PostgreSQL and frontend all passed. This does not validate the current commit; a fresh exact-head CI is required.
- Commit: `dfe83c055f1e7a630ddf7adafa7e92e2db5c5e76`. No browser/CORS test is claimed.


## IMF SDMX 3.0 latest-version selector — 30 December 2026

- Rechecked the observation endpoint against published SDMX 3.0 examples. Observation paths use `~` for latest dataflow version (`/data/dataflow/{agency}/{dataflow}/~/{key}`). The `+` wildcard in a datastructure link is a different context and was incorrectly reused in the observation URL.
- Updated `src/satory/imf_data.py` to request `~/` and `tests/test_imf_data.py` to assert that path. Period filters, DNS pinning, redirect rejection and response-size bounds are unchanged.
- The published sample confirms the expected envelope and indexed observations, but is not a live IMF response. A bounded official fetch and normalization remain outstanding.
- Sources: https://apis.io/examples/imf/get-data-response/ ; https://bd-econ.com/imfapi2.html ; https://pedrobtz.github.io/imf.data/articles/getting-started.html .
- Commit pending CI. PR #2 remains Draft; browser/CORS checks for the globe layers remain outstanding.


- Follow-up: aligned the synthetic PostgreSQL CI seed's stored IMF endpoint URL with the same `~/` latest-version selector (`4823f5231dfc3c7c3e39e14c65072f70e77830cb`). This keeps fixture metadata consistent with the corrected client path. Exact-head CI is required again.


## IMF endpoint selector and current dataflow correction — 30 December 2026

- A current IMF SDMX 3.0 client constructs the data endpoint as `/data/dataflow/{agency}/{dataflow}/{version}/{key}` with default `version="+"`. Reverted the earlier `~` selector to `+`; the previous change was incorrect.
- Replaced the synthetic legacy `IFS` fixture with the documented current `IMF.STA/CPI` flow and example key `USA.CPI._T.IX.M`. The CI config explicitly maps `COUNTRY` and `INDEX_TYPE` to Satory's country/indicator fields.
- Updated the request test and synthetic PostgreSQL seed. This corrects request metadata; it is not evidence of a successful live IMF request. A bounded live fetch and normalization remain release gates.
- References: [IMF API](https://data.imf.org/en/Resource-Pages/IMF-API); [CPI dataflow/key example](https://github.com/pedrobtz/imf.data/blob/main/vignettes/getting-started.Rmd); [version and URL construction](https://github.com/pedrobtz/imf.data/blob/main/R/sdmx_api.R).
- CI #627 passed Python, frontend and PostgreSQL on the preceding head `ae1f6e405962c0a6b5dd72cf493de278a3d5df15`. New CI is required for this correction. PR #2 remains Draft; globe browser/CORS validation remains outstanding.


## IMF CPI CI integration alignment — 30 December 2026

- CI #630 on the prior exact head passed Python and frontend, but PostgreSQL integration caught a stale assertion in `scripts/verify_statistics_integration.py` that still expected the old `IFS/A.USA.PCPI` fixture.
- Updated the static IMF client fixture to the current CPI dimensions (`COUNTRY`, `INDEX_TYPE`, `COICOP_1999`, `TYPE_OF_TRANSFORMATION`, `FREQUENCY`, `TIME_PERIOD`) and updated the persistence assertions to the new dataset key and 14 dimension rows across two observations.
- Commits: integration fixture `ee3d04e`; final legacy SQL assertion cleanup `9d25364`. Exact-head CI is required again.
- This CI failure was a test-fixture mismatch, not a production IMF request failure. Live IMF response validation and globe browser/CORS checks remain open.


## Exact-head CI result — 30 December 2026

- CI #633 passed all three jobs on feature head `2886c63ffa03a4cf0d396c92f12cf05467258033`: Python (Ruff + pytest), frontend production build, and PostgreSQL 16/PostGIS schema plus persistent ingestion integration.
- The passing database integration includes the current IMF CPI synthetic endpoint, its documented dimension order, scheduler admission and duplicate-snapshot persistence assertions.
- No live IMF observation request or globe browser/CORS validation is claimed. PR #2 remains Draft until those release gates are completed.


## Exact-head CI confirmation — 30 December 2026

- CI #634 (run `52717189593`) completed successfully on exact feature head `cdd4f90558178f1553b4c3cb49db82627e14d5e6`.
- All three jobs passed: Python (Ruff + pytest), frontend production build, and PostgreSQL 16/PostGIS integration.
- This validates the current branch head for the existing CI suite. It does not replace the outstanding live IMF SDMX 3.0 response validation or browser/CORS testing of the globe's external data layers.
- PR #2 remains Draft. Next: establish a repeatable browser-level smoke test for globe layer toggles, viewport refresh/cancellation, provider CORS behavior and feature-detail metadata; then validate a real official IMF observation response.


## Exact-head CI #635 — 30 December 2026

- CI #635 (run `52717721522`) completed successfully on exact feature head `83cca2e8571734751ee05a4e94d45242087ef8ae`.
- All three jobs passed: Python (Ruff + full pytest), frontend production build, and PostgreSQL 16/PostGIS integration.
- This is the first CI run validating the handoff-only documentation commit after CI #634. It does not validate external-provider browser CORS behavior or a live IMF SDMX 3.0 observation payload.
- PR #2 remains Draft. Next release gates: repeatable browser smoke test for external data providers and globe layer interactions; obtain and normalize one representative live IMF response.

## Public phone-directory result cap correction — 30 December 2026

- Fixed the telephone-directory result pipeline: previously the first 5,000 raw Overpass elements were selected before public-POI/phone filtering, so unrelated records could consume the cap and hide valid public organization contacts later in the response.
- The layer now filters to named public POIs with `phone` or `contact:phone` first, excludes residential building types, then applies the 5,000-feature display cap. The truncation status now reflects the filtered candidate set.
- Commit: `3d9eb43fe9d0a7af0d46599a6bf0cde90a7e548e`. Exact-head CI is required; no test pass is claimed for this change yet.
- CI #642 (run `52719769029`) passed all four jobs on the previous exact head `21172b5b57697fd34a53654edeffdc4619c7058b`: Ruff + pytest, frontend build, PostgreSQL 16/PostGIS + persistent RSS integration, and Chromium/Playwright browser smoke tests. This run does not validate the new phone-directory correction.
- PR #2 remains Draft. Live official IMF SDMX 3.0 observation validation and cached backend ingestion for high-volume external sources remain open release gates.


## Exact-head CI #643 — 30 December 2026

- CI #643 (run `52720516844`) completed successfully on exact feature head `0d8819b489ca59d020f9f24626f0134ada0ad79e`.
- All four jobs passed: Python (Ruff + pytest), frontend production build, Chromium/Playwright browser smoke, and PostgreSQL 16/PostGIS schema plus persistent RSS ingestion integration.
- This is the first full CI run validating the public phone-directory result-cap correction from commit `3d9eb43fe9d0a7af0d46599a6bf0cde90a7e548e` and the accompanying handoff commit.
- CI coverage still does not include a targeted assertion for the specific 5,000-record filtering edge case. Live official IMF SDMX 3.0 observation validation and cached backend delivery for high-volume globe layers remain open release gates.
- PR #2 remains open, mergeable and Draft; do not merge until remaining release gates are addressed.


## Public phone-directory regression coverage — 30 December 2026

- Extracted the public telephone POI selection policy into `frontend/src/phone-directory.ts` so it can be tested independently of Cesium rendering.
- The selector now explicitly requires a name (`name` or `name:en`), a phone/contact:phone value and a public POI category; it excludes residential house/building tags, then applies the display limit and reports truncation based on eligible candidates.
- Wired the selector into the telephone-directory thematic layer. Other OSM thematic layers retain their existing 5,000-element cap behavior.
- Added a Playwright browser regression test with mixed input records proving that unrelated, residential and unnamed records do not consume the cap, eligible records beyond those entries remain visible, and truncation is calculated after filtering.
- Commits: helper `c7a053fee48a0777e6e635f1b1e665b6e1fab6bf`; integration `4b83ebe501310d95975abbf9107a50183665e680`; browser regression `d52d965d1ea5a0a7e26f3c77343da17c01395847`.
- Exact-head CI is required; no test result is claimed yet. PR #2 remains Draft.


## Exact-head CI #649 — public phone-directory regression — 30 December 2026

- CI run `52721526978` completed successfully on exact PR head `3ef66406ba1360dfda4820b954c5b7a5b845febf`.
- All four jobs passed: frontend production build, Python Ruff/pytest, Chromium/Playwright browser smoke (including the new filter-before-cap regression), and PostgreSQL 16/PostGIS schema plus persistent RSS ingestion.
- The phone-directory selector regression now has an exact-head green CI result. This closes the specific 5,000-record filter-order test gap noted above.
- PR #2 remains open, mergeable and Draft. Outstanding release gates remain live official IMF SDMX 3.0 observation validation, cached backend delivery for high-volume globe sources, and broader viewport/feature-detail integration coverage.


## Bounded Overpass browser cache — 30 December 2026

- Added `frontend/src/overpass-cache.ts`: process-local/browser-memory LRU cache for successful Overpass responses, with a 5-minute TTL, at most 8 entries and a 16 MiB serialized-payload byte budget. No disk persistence or personal data storage is introduced.
- Routed industrial, government, places/landmarks and public phone-directory viewport queries through one fallback-aware fetch helper. Exact repeated queries in the same browser tab reuse cached responses; failed and aborted requests are not cached. The existing 8 MiB per-response streaming cap remains in place.
- Cache hits are identified in the layer status. Added Playwright coverage for TTL expiry, LRU eviction and oversized-entry rejection.
- Exact-head CI #654 (run `52722404541`) passed all four jobs on `97e4a069f8990ea9f92109636069ba7a2cf3b8b7`: frontend TypeScript/Vite build, Python Ruff/pytest, Chromium/Playwright browser smoke (including cache tests), and PostgreSQL 16/PostGIS schema plus persistent RSS ingestion.
- Scope limitation: this is a per-tab client cache, not a shared backend cache. It reduces repeated requests from the same browser session only; cross-user caching, durable refresh scheduling and production source ingestion remain open.
- PR #2 remains open, mergeable and Draft. Next priorities: shared backend cache/ingestion for high-volume OSM layers and live official IMF SDMX 3.0 observation validation.


## Authenticated server-side Overpass API and process cache — 30 December 2026

- Added `src/satory/overpass.py` with fixed query templates for industrial sites, government institutions, places/landmarks and public telephone POIs. The API never accepts caller-supplied Overpass QL or arbitrary upstream URLs.
- Added authenticated `GET /api/v1/map/osm` with strict geographic bounds and per-layer viewport limits. It returns an `OSMElementCollection` envelope containing source, cache status, candidate count, truncation flag and raw OSM elements.
- Upstream requests use only two allowlisted HTTPS Overpass endpoints, public-DNS validation and pinned connections, redirects disabled, 35-second timeout and 8 MiB response cap with fallback.
- Added process-wide LRU cache shared by authenticated requests handled by the same API process: 5-minute TTL, 8 entries, 16 MiB serialized payload budget. This is not durable and is not shared across multiple API worker processes/replicas.
- Server enforces the public phone-directory policy again: requires a name, phone/contact:phone and public POI category; excludes residential house/building tags before the 5,000-element cap.
- Added service tests for fixed query templates, bbox/zoom bounds, cache TTL/LRU/byte caps, phone filtering and cache hits; API tests cover authenticated access, response contract and invalid bounds.
- CI #664 (run `52723586115`) passed all four jobs on exact code head `72af7559c4434ae7e40b34cbb7e6a6cf7b6936c9`: Ruff + full pytest, frontend build, Chromium browser smoke, PostgreSQL 16/PostGIS schema and persistent RSS ingestion.
- Integration limitation: current Cesium preview still uses its per-tab browser cache and direct Overpass fetch. It is not yet wired to this authenticated API because frontend OIDC bearer-token/session integration is still outstanding. Next: connect the globe to the authenticated API, then evaluate a durable cross-worker cache/rate limit. Live IMF SDMX 3.0 observation validation remains a separate release gate.
- PR #2 remains open, mergeable and Draft; do not merge until release gates are addressed.


## Browser OIDC PKCE foundation — 30 December 2026

- Added `frontend/src/oidc.ts` with configurable OpenID Connect discovery, Authorization Code + PKCE (S256), cryptographically random state/verifier, exact issuer validation, HTTPS endpoint checks, token-endpoint exchange and in-memory bearer-token expiry handling.
- Added a visible sign-in control to the globe shell. It is disabled when the public SPA client configuration is absent; no client secret or bearer token is stored in localStorage. The PKCE verifier/state are short-lived sessionStorage values and are removed during callback processing.
- Documented `VITE_OIDC_ISSUER`, `VITE_OIDC_CLIENT_ID`, optional `VITE_OIDC_AUDIENCE` and `VITE_OIDC_REDIRECT_URI` configuration in `frontend/README.md`.
- Added a Playwright regression asserting the OIDC client exposes no token and fails closed when configuration is absent.
- Important scope: the browser has not yet been wired to pass the OIDC token to `GET /api/v1/map/osm`; the existing globe fetch path remains unchanged until the next integration step. A real identity-provider round trip also requires deployment-specific issuer/client/redirect registration and CORS configuration.
- Follow-up hardening handles provider-denied callbacks and OAuth responses that omit `expires_in` (bounded five-minute in-memory default). CI run `52725503818` passed all four jobs on exact code head `8770e794729648ca3cda9c52a77c1312daf95488`: frontend build, Python Ruff/pytest, Chromium/Playwright browser smoke (including the OIDC fail-closed regression), and PostgreSQL 16/PostGIS plus persistent RSS ingestion. PR #2 remains Draft.


## Cesium authenticated OSM API integration — 30 December 2026

- Replaced direct browser-to-Overpass requests for all four OSM layers (industrial sites, government institutions, places/landmarks and telephone directory) with authenticated `GET /api/v1/map/osm`. The browser sends only a bearer access token and bounded viewport parameters; fixed Overpass query templates, upstream endpoint allowlisting, DNS pinning, response caps and server-side phone-directory policy remain on the API.
- Added `frontend/src/satory-map.ts` as the typed request builder. It validates coordinates and constructs the API URL/Authorization header. The old browser-side live Overpass CORS smoke test was replaced with a deterministic test of the authenticated API request contract.
- The browser checks token validity before serving local cache entries and clears cached OSM data, active OSM layers and in-flight requests on logout or API 401. API 403 is reported separately. Aborted viewport requests are treated as normal cancellation.
- Added exact-origin CORS configuration through `SATORY_CORS_ALLOWED_ORIGINS` (JSON array); wildcard hosts, paths and userinfo are rejected. CORS permits only GET and the Accept/Authorization headers. Vite development proxy forwards `/api` and `/health` to local API port 8000.
- Added `tests/test_config.py` for exact CORS origin validation and wildcard/path rejection. Updated viewport precision from two to four decimal places to avoid collapsed regional bounding boxes.
- Updated `frontend/README.md` with frontend and API OIDC settings, audience matching, identity provisioning, CORS and development proxy requirements.
- CI run `52727168836` passed all four jobs on exact code head `53f3dc211ffe53fdb49488ea83a909dd38320ffc`: frontend build, Python Ruff/pytest, Chromium/Playwright browser smoke (including authenticated request construction), and PostgreSQL 16/PostGIS plus persistent RSS ingestion.
- Deployment gate remains: configure a real OIDC provider/client, matching issuer/audience/JWKS, redirect URI and any cross-origin allowlist; provision a Satory user for the OIDC subject; then run a real sign-in and authenticated OSM viewport request. The CI test validates request construction and backend contracts, not a live identity-provider round trip. The backend OSM cache remains process-local, not shared across replicas. Live IMF SDMX 3.0 observation validation remains open.
- PR #2 remains Draft; do not merge until deployment/authentication and remaining release gates are satisfied.


## OIDC JWT cryptographic regression coverage — 30 December 2026

- Added a real RSA-2048 signed-token regression to `tests/test_auth.py`. The test uses PyJWT's actual RS256 verification rather than mocking `jwt.decode`, while keeping JWKS retrieval deterministic through a test signing-key provider.
- Verifies acceptance of a correctly signed token and rejection of wrong audience, wrong issuer and a signature made by a different key. Existing tests still cover missing OIDC configuration and invalid-token handling.
- Commit: `c6ab878e9d92252cc17e838888f4b715e7a287cf`.
- GitHub PR metadata confirms this is the current PR #2 head. No Actions run or status check was returned for this exact commit at the time of this update; the regression is committed but not yet CI-validated. The test does not replace a live identity-provider/JWKS network round-trip.
- PR #2 remains open, mergeable and Draft. Live OIDC deployment validation and live IMF SDMX 3.0 observation normalization/persistence remain release gates.


## OIDC discovery retry resilience — 30 December 2026

- Fixed a transient-failure trap in the browser OIDC client: a rejected discovery-document request was cached forever in the module-level promise, preventing later sign-in attempts from recovering without a page reload.
- Extracted a small discovery fetch helper with injectable fetch transport and clear validation of exact issuer plus HTTPS authorization/token endpoints. The cached discovery promise is now cleared on rejection so subsequent sign-in attempts retry.
- Added a Playwright browser regression that simulates HTTP 503 followed by a valid discovery document and asserts recovery on the second attempt.
- Commits: `553e5c83cc819bc58d06c72cd7258d73a973a42c`, `ebf507eee5c7a18d2e30bc3660434784d2b02895`.
- Exact-head CI has not yet been observed for this increment. This is deterministic browser coverage, not a live identity-provider round-trip.
- PR #2 remains Draft; deployment-specific OIDC validation and live IMF SDMX 3.0 ingestion remain open release gates.


## Authenticated OSM API rate limiting — 30 December 2026

- Added a thread-safe sliding-window limiter per provisioned Satory user to protect the authenticated OSM endpoint and upstream Overpass services: 60 requests per 60 seconds, returning HTTP 429 with a `Retry-After` header.
- The limiter is bounded to 10,000 subject buckets and uses an LRU eviction policy. Expired timestamps are pruned only for the current subject, avoiding a full-map scan on each request.
- Added unit coverage for window expiry, retry timing, user isolation and bounded subject storage, plus an API regression proving a limited request never reaches Overpass.
- Implementation commits: `bc53be00a0ad4796327438a089af515d55ada7f2`, `46e598dcc4f7dd2e52c980c4ee421f04c3bccdc2`, `cce7be83dbec1fb1d4663acafcc027d7f7915686`, `124bddf33b9cb5d958ba3cea826713c05fcf5dad`, `3f5ae1f93315434a4d3e02431263ffe27a2c6dd9`.
- This limiter is process-local. Production deployments with multiple API workers/replicas still need a shared Redis/database-backed limiter or equivalent edge rate limiting; this increment does not claim cross-replica enforcement.
- Exact-head CI is pending. PR #2 remains Draft; live OIDC and live IMF SDMX 3.0 ingestion remain release gates.


### Rate-limit configuration follow-up — 30 December 2026

- Exposed validated settings `SATORY_OSM_RATE_LIMIT_REQUESTS` (1–10,000; default 60) and `SATORY_OSM_RATE_LIMIT_WINDOW_SECONDS` (>0–3,600; default 60).
- API startup now uses these settings; `.env.example` and root README document defaults and the process-local deployment limitation.
- Added configuration tests for defaults, overrides and rejected out-of-range values.
- Commits: `14e5f38b96e272bcdb516ad7101142694beadefb`, `098501eec3f591c2ffb36910448980bcc70088fc`, `dda358c41ad864fd0305a9e72d5768d1072ff651`, `0d60f0d316cf80f46bb12be6a1c9cae17c0c335b`, `bda707c6bc1934d1c130ef82839e218052e95b26`.
- CI run `52730147053` is in progress; poll all four jobs before reporting final status.
- CI run `52730147053` exposed one Ruff import-order issue in the new limiter module; fixed by importing `Callable` from `collections.abc`. That run's browser/database jobs were cancelled after the Python lint failure, so it is not a passing full CI run. Recheck the new exact-head workflow before calling this complete.
- Follow-up CI run `52730147053` failed at Ruff before pytest; the reported `Callable` import was corrected in `9eda610a2b9b5654ae22d2e35e9fe81cc3a93b3b`. The subsequent run `52730454474` was reported cancelled and its job endpoint was unavailable; exact-head full CI remains unverified.

## CI failure diagnosis and targeted fix — 30 December 2026

- CI run #719 (52730584293) ran on exact code head `765fcb92e41cbd0e9c2437f38a778ca7ab010034`.
- Ruff passed; pytest collected 219 tests and reported 218 passed, 1 failed. Failure: `tests/test_map.py::test_osm_map_endpoint_returns_authenticated_cached_layer`.
- Root cause: the OSM endpoint now rate-limits by authenticated `request.user_id`, but that test's mocked request context supplied only `connection`. The production endpoint was not shown to fail; the test fixture no longer represented the authenticated request contract.
- Fixed the fixture to include `user_id=uuid4()`. Commit: `ffbe80b399b9114c88e59b2e5aaed09013413fc7`.
- Re-fetched `tests/test_map.py` from the feature branch and verified the updated fixture is present.
- The fix commit currently has no check-runs returned yet. The failed run belongs to the parent SHA; do not report the new head as CI-green until a fresh exact-head run passes all four jobs.
- Next: obtain fresh CI for `ffbe80b399b9114c88e59b2e5aaed09013413fc7`; if Actions does not trigger, investigate a supported workflow-dispatch or rerun path that checks out the new head. Keep PR #2 Draft.
## OIDC deployment wiring follow-up — 30 December 2026

- CI #721 (`52731246760`) passed all four jobs (Python, frontend, browser, PostgreSQL) on exact head `9bec7ca0784158fe82f12580c8189cc34ff5a46f`; the earlier OSM test-fixture failure is resolved.
- Reviewed `compose.yaml` and found the API container did not receive OIDC issuer/audience/JWKS, CORS allowlist, or configurable OSM rate-limit environment values from the host `.env` file. Added explicit Compose pass-through for all six settings.
- Added `SATORY_CORS_ALLOWED_ORIGINS=[]` to `.env.example` and corrected the frontend README, which incorrectly described the authenticated OSM API as not yet connected.
- Commits: `964a25bc548a16d8b233b4a89a00c7b548f91dc2`, `13b3b6f6f536898b33f0860e360b33920e3cb825`, `afbbe1b54980f9849809f6fa3c4541f1ffd59f0e`.
- A real OIDC round-trip is still not testable without the deployment's actual issuer, public SPA client ID, registered redirect URI, matching API audience/JWKS URL, and an active provisioned Satory subject. No secrets or identity-provider configuration were available in the repository. Do not claim live login validated.
- Next: validate Compose environment rendering in CI, then perform live provider login and authenticated `/api/v1/me` plus `/api/v1/map/osm` requests once the real provider configuration and test identity are supplied.

## Shared Redis rate limiting — 30 December 2026

- Added `src/satory/redis_rate_limit.py`: atomic Redis Lua sliding-window enforcement shared across API replicas. Per-user Redis keys use SHA-256 subject hashes; raw user IDs are not written to Redis keys.
- The authenticated OSM route runs the synchronous Redis operation in FastAPI's thread pool. A Redis outage returns HTTP 503 (fail closed); it does not silently downgrade to per-process limiting when Redis is configured.
- Docker Compose adds ephemeral Redis 7, API dependency/health gating and `SATORY_REDIS_URL`; README and `.env.example` document local and production configuration. Redis is a transient service, not canonical data storage.
- Added focused unit tests for Lua invocation, hashed subject keys and Retry-After propagation.
- Latest docs/code head: `cc3f356e5a97f546ce86aa80a7ed624fafe06e47`. CI run #727 (`52732227020`) has been created for this head; jobs were not yet available at last poll. Do not mark this increment CI-validated until all jobs pass.
- Remaining separate gates: live OIDC provider round-trip and live official IMF SDMX 3.0 observation normalization/persistence.

## Redis readiness gate — 30 December 2026

- Extended `/health/ready` to check Redis connectivity when the shared Redis limiter is configured. A Redis outage now makes readiness return HTTP 503 instead of allowing an unready API replica into service.
- Added a Redis ping method and focused tests for connectivity plus readiness fail-closed behavior.
- Commits: `50ef3df1c2f3dfb2d718e411cc43bd611efabda2`, `4cd66ba57f7f496ac827656be49d8d4251f451bb`, `4027cb82d26f9a361acccef338a99153be23ab9d`, `56c582b6d3cf4f0c7796a4360da9750add586193`.
- CI for the latest head has not yet been returned. Do not mark the Redis increment validated until exact-head CI passes.


## Redis readiness CI lint correction — 30 December 2026

- CI run #732 (`52732904118`) passed PostgreSQL, browser smoke and frontend build, but Python stopped at Ruff before shell syntax and pytest.
- Ruff reported one overlong HTTPException line in `src/satory/main.py` and import-order issues in `src/satory/redis_rate_limit.py` and `tests/test_map.py`.
- Applied formatting and import-order corrections in commits `82e774f66a039515b784d35d4a5a57fa567df1ae`, `329f9a2bc0b576a49253205cc279afcd99140aea`, and `f9447d3162ba2792d19eec773d35c3b5bf372815`.
- A fresh exact-head CI run has not yet been returned. Redis readiness remains implemented but not CI-validated until Python/Ruff/pytest and the other jobs pass on the latest head.


## Redis readiness Ruff import-order correction — 30 December 2026
- CI run #734 (`52735307205`) confirmed database, frontend and browser jobs were still running; Python failed at Ruff before shell checks and pytest.
- The remaining finding was import grouping in `src/satory/redis_rate_limit.py`: standard-library imports must precede a blank line and the third-party Redis import.
- Corrected the import block in commit `f5873a2f32483b64ff1633e23edd5db9426ab79d`. A new exact-head CI run is required; do not claim validation until all jobs pass.


- Follow-up run #735 (`52735497439`) for the corrected import commit was cancelled before GitHub exposed any jobs; no pass/fail conclusion can be drawn from it. The branch file was re-fetched and confirms the corrected standard-library/third-party import separation. A fresh complete PR run is still required.


## Redis import lint follow-up — 30 December 2026
- Exact-head CI run `52735684505` still failed Ruff I001 in `src/satory/redis_rate_limit.py`; the prior import-block change did not resolve the linter's classification/order rule. Frontend passed; database and browser jobs were still running when checked.
- Removed the module-level Redis import and moved client construction to a local import in the limiter constructor. Updated tests to patch `redis.Redis.from_url` directly. This avoids an unnecessary module-level import block while preserving the same client and test behavior.
- New commit(s) are awaiting exact-head CI; no pass is claimed yet.

## Redis import lint follow-up — 30 December 2026 (second correction)

- Exact-head CI run 52736249865 passed frontend build, browser smoke and PostgreSQL integration, but Python failed at Ruff I001 in the Redis limiter's standard-library import block before shell checks and pytest.
- Replaced the three from-imports with alphabetically ordered module imports and qualified references in `src/satory/redis_rate_limit.py`. Commit: `8af2d483b85b710b6803da8856ecd9a6998a275e`.
- A fresh exact-head CI run has not yet appeared for this commit. Do not claim Python validation or full CI green until Ruff, pytest and all other jobs pass.


## Full CI recovery and Compose validation gate — 30 December 2026

- CI run #742 (`52739208268`) passed all four jobs on exact code head `c58dab940295d5a97f49f69180812b9c199088f6`: Python (Ruff, shell syntax and pytest), frontend production build, Chromium browser smoke tests, and PostgreSQL 16/PostGIS/pgvector schema plus persistent RSS-ingestion checks.
- Added an explicit `docker compose config --quiet` validation step to the database CI job so Compose interpolation and service configuration are checked before the database image build.
- Workflow commit: `395f164c77fb60aaea155fda66de7e7279775ade`. This workflow change requires a new exact-head CI run; the previous #742 result validates its parent code head, not the new workflow revision.
- Live OIDC provider login and authenticated map access remain unverified pending real issuer/client/redirect/audience/JWKS settings and a provisioned test subject. Live official IMF SDMX 3.0 observation normalization and PostgreSQL persistence also remain open.
- Shared Redis rate limiting and readiness are now included in the successful #742 Python and database CI run. Production still requires deployment configuration and operational verification.

## Live IMF SDMX 3.0 pre-ingestion gate — 30 December 2026

- Added `scripts/verify_imf_live.py`, a read-only command that calls the official IMF SDMX 3.0 client and runs the production normalizer. It reports status, normalized count, a bounded sample, and raw-response SHA-256; it never writes to PostgreSQL, object storage, or the scheduler.
- Documented the command and default `IMF.STA/CPI`, `USA.CPI._T.IX.M` selector in the root README.
- The live call itself is not confirmed from this session: the IMF API endpoint could not be retrieved through the available web transport, which is not evidence that the IMF service is down. Run `python scripts/verify_imf_live.py` from a network-enabled Satory environment; treat HTTP/auth/network errors as blocked, and do not enable/persist the feed until a real response normalizes successfully.
- CI #744 (`52740329839`) passed all four jobs, including the explicit Docker Compose configuration check, on the then-current head. The live-test script and README/handoff follow-up are newer commits and need their own exact-head CI result.


## OSM response-body cancellation — 30 December 2026

- Fixed a browser race where an OSM request could be aborted after the HTTP response headers arrived but while the response body was still streaming. The resulting body-read rejection was previously surfaced as a layer-load failure.
- The map fetch path now treats body-read errors as normal cancellation when the request's AbortSignal is set, and checks cancellation before validating/caching the payload. This prevents a stale viewport request or logout cleanup from being reported as a failed data load.
- Commit: `0b95fee47bdfbd1a2cfebbf0e4ab463bfb091da0`.
- Exact-head CI has not yet been returned; do not treat this change as validated until the full required workflow passes.


## OSM response-body cancellation — exact-head CI verified — 30 December 2026

- Full CI run #765 (run ID `52755195269`) passed all four jobs on exact PR head `d4016852e600b820b79db01bf6ad59a1325db4ec`: Python, frontend, PostgreSQL integration and Chromium browser smoke.
- This validates the OSM response-body cancellation fix at code commit `0b95fee47bdfbd1a2cfebbf0e4ab463bfb091da0`, together with the documentation head.
- PR #2 remains open, Draft and mergeable. Passing CI does not close live OIDC, live IMF SDMX 3.0, deployment, backup/restore or operational release gates.


## OSM telephone-directory privacy parity — 30 December 2026

- Aligned the browser phone-directory filter with the API's complete residential-building exclusion set: apartments, bungalow, cabin, detached, dormitory, farm, ger, house, houseboat, residential, semidetached_house, static_caravan and terrace.
- Added a browser regression that checks the full exclusion set and confirms named public POIs with phone numbers remain eligible; expanded the backend parameterized regression for the same newly covered values.
- Commits: `3fca93dc7f5e01189eae506abe2e7d6ac474dcfc`, `0cb0b40dbc04b70f907bcec102d3f4f97931a2b0`, `3ab50b8fc16ab43cb918802701ef813ce65d17b9`.
- CI #776 passed all four jobs on parent head `49d73579cd7373ad2ee0ac0c80a0c026d1061108). These privacy-parity changes are newer and require exact-head CI before being marked validated.


## OSM telephone-directory privacy parity — exact-head CI verified — 30 December 2026

- CI #779 (run ID `52763102017`) passed all four jobs on exact PR head `8f87ac5c94c43be745c5f79ce942a9b8e443c2a1`: Python/Ruff/pytest, frontend build, Chromium browser smoke and PostgreSQL 16/PostGIS/pgvector plus persistent RSS ingestion.
- This validates parity between the browser and API residential-building exclusions, including the added cabin, farm and ger regression cases.
- PR #2 remains open, Draft and unmerged. Live OIDC, live IMF SDMX 3.0 and production deployment/operations remain separate release gates.


## OSM phone-directory query and residential-part privacy — 30 December 2026

- Telephone-directory Overpass templates now retrieve both `name` and `name:en` for `phone` and `contact:phone`, matching the existing public-POI eligibility filter and avoiding loss of English-name-only records.
- Server and browser privacy filters now reject residential values in both `building` and `building:part` tags.
- Added focused Python and Playwright regressions for English-only names and residential building parts.
- Code commits: `088a6f94f9af6e26f5368accfc3037b0bd882b95`, `30caa91fdb9f4f98d57c817c2927479902d7da9d`, `52bc01544a3a45bb20b3fc1905902989cf9bfa27`, `c128fcd1bf415a5fc1ec2eca755f75e7341b9c93`.
- Prior handoff-only CI #780 (`52763352442`) passed all four jobs on parent head `a3eacbbbbeb13ab61c2936d557a56b58fb79cd93). The code changes above are newer and await exact-head CI.


## AI Gateway provider registry — 30 December 2026

- Added typed AI model/provider configuration under `SATORY_AI_PROVIDERS`, with API keys represented as Pydantic `SecretStr`, HTTPS required for cloud providers, internal HTTP allowed for local inference, unique model IDs and model/provider cost-tier consistency checks.
- Added `SATORY_AI_ZERO_COST=true` as the default. The provider registry exposes only enabled/configured providers and filters model entries to `free` and `local` tiers in zero-cost mode; paid models become visible only when the operator explicitly disables zero-cost mode.
- Added authenticated `GET /api/v1/ai/providers`, returning safe provider/model metadata without credentials.
- Wired the API container to the new environment settings and documented an Ollama + NVIDIA NIM configuration example.
- Added focused tests for zero-cost filtering, paid-mode visibility, missing credentials, disabled providers, local HTTP endpoints, HTTPS-only cloud endpoints, duplicate model IDs, tier validation, authentication and secret redaction.
- This is a provider registry/configuration foundation only. Chat completions, routing/fallback execution, usage/cost accounting, and encrypted user/workspace-scoped BYO paid API-key management are not yet implemented. User-provided paid credentials must not be stored in shared environment configuration.
- Code commits: `e22fbd2d79c8cf97c8cac56fa80de77f77d9ebf0`, `90c6fbf9bf5df5407fc01cf5c39aa7fc43a77d53`, `d87692c1f4e84e110e95ffcbe4fd58647ce08d02`, `4683f6ea82ef9fe466c8038a351b7e729e8af789`, `45520964f18f7f81943d28d94ae99e83056d9a48`, `09d165b0e71265a8dcf14b3161db54706fd20bb8`, `6a170930afd80ca65e94d8b1dbab260fb57a9a0b`, `8b083d65f622c37a4facdd1e2f982a65ad121381`.
- Exact-head CI run #791 (`52772114113`) was pending at handoff update time. Do not mark the increment validated until Python/Ruff/pytest, frontend, browser and PostgreSQL jobs all pass.


## AI Gateway registry — exact-head CI verified — 30 December 2026

- Follow-up cleanup removed unused imports from `src/satory/ai_gateway.py` in commit `a0f70255d11d3a10b2d871c8eb5d5c4dab2afb71`.
- CI #793 (run ID `52772238411`) passed all four jobs on exact feature head `a0f70255d11d3a10b2d871c8eb5d5c4dab2afb71`: Python/Ruff/pytest, frontend build, browser smoke and PostgreSQL 16/PostGIS/pgvector integration.
- The earlier CI #791 run was cancelled after the feature branch advanced; #793 is the validating run. PR #2 remains Draft/open/unmerged.

## AI Gateway chat router — 30 December 2026

- Added an injectable async OpenAI-compatible chat router for configured providers (including compatible endpoints such as NVIDIA NIM and Ollama).
- Requests are pinned to one explicitly selected provider/model. The router does not silently retry or fall back to another provider.
- ZERO-COST blocks paid models regardless of the caller flag. Outside ZERO-COST, paid execution still requires an explicit trusted-code `allow_paid=True`; no user-facing paid execution endpoint has been added.
- API keys are sent only in the provider Authorization header and are not included in completion results or sanitized provider errors. HTTP errors, timeouts and malformed responses are converted to bounded errors.
- Token usage and finish reason are returned when supplied by the provider, as a foundation for later cost accounting.
- Added mocked transport tests for request format, usage parsing, ZERO-COST enforcement, explicit paid authorization, error redaction, disabled providers and no-fallback behavior.
- This is an internal transport/service layer only. Streaming, tool calls, provider-native adapters, user/workspace encrypted BYO key storage, consent controls, quotas and cost ledger remain outstanding. Do not expose paid requests to ordinary users until those controls exist.
- Commits: router `9f1e98865f5a31ea361c7fa0c4ddde287b392494`; tests `f71a41194bae210b498920cdadef05a4e26f17d2`; style `0f932a68610e2a1295aecfc48ea3363fd2c93f14`.
- CI #794 (run ID `52772616951`) passed all four jobs on the previous documentation-only head `772651e50c9d8e5c0151eede85e26794a358e274`. The router commits above still require a fresh exact-head CI run.

## AI BYO credential vault — 30 December 2026

- Added `osint.ai_provider_credentials` in Alembic revision `0014_ai_provider_credentials`, with user or workspace ownership, uniqueness per provider/scope, authenticated ciphertext constraints, and forced PostgreSQL RLS.
- Personal credentials are visible/manageable only by their owner. Workspace credentials are visible to members; only owners/admins can create, replace or delete them. CI's RLS verifier now checks cross-user isolation and workspace write permissions.
- Added AES-256-GCM encryption with random 12-byte nonces and tenant/provider-bound additional authenticated data. The master key is supplied as `SATORY_AI_CREDENTIALS_ENCRYPTION_KEY` (base64-encoded 32 bytes) to the API container only. The API never returns plaintext or ciphertext; list responses expose only provider ID and last four characters.
- Added authenticated endpoints: `GET /api/v1/ai/credentials`, `PUT /api/v1/ai/credentials`, and `DELETE /api/v1/ai/credentials/{provider_id}`. Keys can be stored only for enabled cloud providers in the server-side allowlist; user-supplied provider URLs are not accepted.
- The provider catalogue can now advertise configured cloud providers without operator keys when the vault is configured, allowing a user to attach their own credential. CORS permits the credential-management methods.
- Added vault unit tests for encrypt/decrypt, tenant/provider AAD isolation, invalid master keys, unsupported versions, and SecretStr redaction. CI schema verification now checks the table and forced RLS; the SQL RLS integration fixture checks personal isolation and workspace-admin write rules.
- Key limitation: stored BYO keys are not yet wired into chat execution. The chat router still accepts operator-configured provider credentials only. Do not expose paid chat execution through user keys until credential resolution, explicit per-request consent, spend caps, usage/cost accounting and quotas are implemented. Master-key rotation is also not automated; preserve the key securely.
- Commits for this increment include vault/migration `42b0a78c24c526308cce40de761e354f9cce97d9`, `1569be0940cc8507c7723211ecbd919534d85163`; API and follow-ups are recorded in branch history. A fresh exact-head CI run is required.
- CI #824 (run ID `52777164244`) stopped at Ruff because the credential vault module had been accidentally reduced to imports during an import cleanup; frontend passed, database was cancelled when the branch advanced. Restored the complete vault implementation in `208284d3f2383d268eef7b056b927d34f576af97`. A fresh exact-head CI run is still required; do not mark this increment validated yet.
- CI #826 (run ID `52777517294`) passed Python/Ruff/pytest, frontend and browser; PostgreSQL schema migration passed but the RLS fixture failed because the shared-key test row omitted its required `workspace_id`. Corrected the fixture in `6ffe63f6e4cf79e6f67e69d9fe53cf06ef2f8a6e`; a new exact-head CI run is required.
- Follow-up source inspection found the two personal-key fixture tuples also needed an explicit `NULL` for the newly added `workspace_id` column. Corrected both rows in `3bdce3b3cca97c54cda6f112d03e33b0373691c9`; prior CI #828 is superseded, so validate the newest head only.
- CI #830 passed Python/Ruff/pytest and frontend; PostgreSQL schema verification passed, but the extended RLS script had malformed dollar-quote terminators on its two DO blocks. Corrected both terminators in `ef2430fb54ab803a984eeaee0c9818628c1bbdae` and `65bc08a3e1af8e37e9d266275036f3c07930b90a`. A fresh exact-head CI run must validate the full RLS fixture.


## AI BYO credential resolution foundation — 30 December 2026

- Exact-head CI #833 (run ID `52778558217`) passed all four jobs on code head `271a73f90bc1ba5afca07a7e9891844a04db6faa`: Python/Ruff/pytest, frontend build, Chromium browser smoke and PostgreSQL schema/ingestion job.
- Added `resolve_ai_credential` in `src/satory/ai_credentials.py`. It queries only the authenticated request's RLS-visible personal and workspace rows, prefers the caller's personal key, then an authorized workspace key, and decrypts only the selected row. It returns a `SecretStr` plus scope metadata; it never falls back to an operator key.
- Extended `AIChatRouter.complete` with an internal-only credential override. The selected secret is used only in the provider Authorization header; the configured operator key remains the fallback when no override is supplied.
- Added focused tests for personal-over-workspace precedence, workspace-key resolution, and router use of an explicit tenant credential.
- Commits after #833: resolver `1b209f232df38c5d3539e15c974f425a99a071b9`; resolver tests `b48f8770fee40e70984e854191e10bdfa27a2f43`; router override `960e0aa08e034da1eaeb6ab25caf844908069cb4`; router test/latest head `840d3c2de875579a77fb77ed7aed548dd78912fb`.
- Important: this is a resolution/transport foundation, not a user-facing execution path. No public endpoint currently invokes the resolver and router together. Paid execution remains unavailable to ordinary users pending explicit external-data consent, per-user/workspace quotas and spend caps, durable usage/cost ledger, and auditable authorization. ZERO-COST remains the default and must never silently fall back to a paid model.
- CI #833 validates the preceding head only. No exact-head CI run has yet been returned for `840d3c2de875579a77fb77ed7aed548dd78912fb`; do not mark the new resolver/router override increment validated until all four jobs pass.
- PR #2 remains Draft/open/unmerged.


## AI tenant credential transport boundary — 30 December 2026

- Tightened `AIChatRouter.complete`: a tenant credential override is accepted only as a non-empty Pydantic `SecretStr`, and only for an explicitly configured cloud provider that requires an API key.
- The router now rejects attempts to send a tenant key to a local provider (for example, Ollama), or to pass an untyped/empty override. This prevents a user BYO secret from being forwarded to a local inference endpoint.
- Added mocked no-network regressions for both rejection paths.
- Commits: gateway guard `61001b545783cb8bf4d1022dd7c7d21944dd3593`; tests/latest head `973697b8b3caaa19711b5c397b9e27809747b641`.
- Exact-head CI has not yet appeared for `973697b8b3caaa19711b5c397b9e27809747b641`. Do not mark this increment validated until all required jobs pass.
- This remains an internal transport guard. No public AI execution endpoint exists; consent, quotas/spend caps, usage ledger, audit, task-scoped read-only tools and verified administrator identity mapping remain prerequisites before user-facing BYO execution.


## Guest BYO credential lifecycle foundation — 30 December 2026

- Added `EphemeralGuestCredentialStore` in `src/satory/guest_credentials.py` as a bounded, thread-safe, process-local store for guest provider credentials.
- Session tokens are high-entropy opaque bearer values; only SHA-256 token digests are retained for lookup. Provider secrets are held as `SecretStr`, excluded from record representations, and never written to PostgreSQL, Redis, logs, or the repository.
- The store enforces a 15-minute default TTL, a hard capacity of 256 active sessions, automatic expiry cleanup, provider binding, explicit immediate revocation, and fail-closed capacity handling. The values are configurable at construction for tests and future settings.
- Added focused tests for provider binding, revocation, expiry, capacity, invalid credentials and malformed tokens.
- Commits: module `538d3c2263002992625580f6c40fcba22d15e9e3`, tests `765dd776061e037120f4eadb902cedd00585d0d3`, import-order fixes `52650188c14108acf997fa45cb1a586443edb55a` and `3a141d7a8a6bde6d23f090ebc550bf8ba6c9b5bd`.
- This is only a lifecycle primitive. It is not wired to public API routes, browser sessions, AI completion, guest search, CAPTCHA, or shared cross-process state. A restart or request routed to another API process will not share the session; production deployment must either guarantee a single API process or introduce a carefully bounded, non-persistent shared ephemeral store before enabling multi-worker guest execution.
- Closing a browser tab cannot be reliably detected by the server. The future UI must call explicit revocation on logout/close where possible, while server TTL remains the authoritative cleanup guarantee.
- No tests or CI have been executed for these commits in this environment. Exact-head GitHub Actions verification is required; do not claim this increment is validated or enable guest BYO execution.
- PR #2 remains Draft/open/unmerged.


- Anonymous community API increment: HMAC-signed 30-day guest sessions, public visible-only thread/comment reads, pending-only writes for threads/comments, reports and separate product feedback. Added per-action Redis sliding-window limits and duplicate-report/thread checks. Required config: `SATORY_COMMUNITY_SESSION_SECRET` (32+ chars) and Redis URL. Missing Redis/secret fails closed.
- New API module: `src/satory/community_api.py`; main app includes the router and CORS allows POST plus the guest-session header.
- Not launch-ready: moderator approval/review actions, CAPTCHA, frontend, attachment pipeline, and runtime/CI verification remain outstanding. Pending posts remain invisible until a moderator workflow exists.


## Platform moderator authorization foundation — 30 December 2026

- Added `SATORY_PLATFORM_ADMIN_USER_IDS` as an explicit allowlist of provisioned Satory user UUIDs; the default is empty and denies all platform-admin access.
- Added `require_platform_admin` in `src/satory/auth.py`. It checks the authenticated Satory user ID only; workspace owner/admin roles and external provider/model claims do not grant platform-admin privileges.
- Added focused tests for default-deny, workspace-admin non-escalation, and explicit allowlist success.
- Commits: configuration `f8a66cb68a5b2e2444a8f4dfe581c1fcbbd51c3a`, auth guard `c3340d2068f4b5d7c35b779e4f5e05aac943e3e8`, tests `2de5e32b3f2ab05813b54b131b7ec35dbf3864d6`.
- No moderation routes call this guard yet; no queue/actions, moderation audit table or UI were added in this slice.
- Deployment must explicitly map only the owner and Irisha to their verified provisioned Satory UUIDs. The actual UUIDs are not known/verified here; keep the allowlist empty until provisioned identity mapping is confirmed.
- Exact-head workflow lookup for `2de5e32b3f2ab05813b54b131b7ec35dbf3864d6` returned no runs. Tests have not been executed here; do not claim CI validation.
- PR #2 remains Draft/open/unmerged.
