

## Community moderation API — 30 December 2026

- Added Alembic migration `0016_community_moderation_audit`, creating append-only `osint.community_moderation_audit` with actor FK, target type/ID, action, old/new status, optional reason and timestamp. App DB role has SELECT/INSERT only.
- Added authenticated platform-admin queues for posts/comments, reports and feedback; added typed actions to approve/hide/remove posts, advance/resolve/dismiss reports, and advance/resolve/close feedback.
- Every successful action updates the target and inserts its audit record in the same transaction. Public endpoints still return visible-only content; pending items remain hidden.
- All six moderator endpoints call the explicit platform-admin allowlist guard. Workspace admin membership alone is denied. The allowlist remains empty until the owner's and Irisha's provisioned UUIDs are confirmed in deployment.
- Added focused tests for action payload allowlists and denial of every moderator endpoint to a non-platform workspace admin.
- Commits: migration `9daa32fae5038d672bc360549f4a8992bc247257`, moderation contracts `0bb49dd11d5f54b117885d6682eb9bf60e885f74`, API `7cba0379635da64ff4e6aadf9e3386c635866e1a`, tests `e8c61d1f0663bf3b3c8a935c8f6830db3f94435e`, environment config `a429e5b84455cdcfe30ab590e44803b3294ee6ce`.
- No frontend moderator interface, CAPTCHA, feedback status lookup or upload support yet. Runtime migration/API tests and exact-head CI remain outstanding; do not claim validation.
- PR #2 remains Draft/open/unmerged.


- Follow-up hardening: split report and feedback moderation payloads into distinct action allowlists so reports cannot receive the feedback-only `close` action and feedback cannot receive report-only `dismiss`. Added regression tests. Commits: `8df4e87827164d99783d85356ca830cbc99821b2`, `f045cb58da5313264283bb3a647f4be33cbd26e0`, `4a329be25b33d5b074ca54634e8965f394856db8`.


## Community frontend foundation — 30 December 2026

- Added `frontend/src/community.ts` and mounted it from the existing Cesium globe shell. The new side panel provides public approved-thread browsing, anonymous thread/comment submission, reports, product feedback, and platform-admin moderation tabs.
- Guest tokens remain in module memory (not local/session storage); content is HTML-escaped before rendering. No file uploads are exposed.
- Moderation UI calls authenticated endpoints and fails closed on 403/unauthenticated responses. It does not infer admin status from workspace role.
- Added Playwright coverage for safe rendering, guest-token submission headers, feedback reference display, and non-admin moderation denial.
- Commits: UI module `3e3402270740fd0dd2cca6dc52bda4269d2f9923`, shell mount `76fef2ddb49f5f774d89b93dc7f8d7a115eb3630`, styles `852cab73325c1ed8b4e3b1a3a8c35e63455554f3`, browser tests `74818db6e545e51b3cd23366045d86064b0161b0`, frontend documentation `[updated in next commit]`.
- Still not implemented: CAPTCHA/adaptive challenge, upload handling, feedback status lookup for anonymous users, thumbs-up/down usefulness feedback, and full end-to-end runtime verification.
- Build and Playwright tests have not been run locally or by exact-head CI yet. Do not mark the UI verified or public-ready.
- PR #2 remains Draft/open/unmerged.


## Geolocated multi-source news workspace — 30 December 2026

- Added authenticated read-only `GET /api/v1/news/events` over the active source registry's current article versions. Articles are returned even when no canonical event has yet been extracted.
- When a document version is linked to a canonical event, the API includes event classification/timing and the latest available PostGIS location geometry with location role, precision and accuracy. No coordinates are inferred or fabricated from article text.
- Filters: text, publisher/source name or UUID, event type, country, date range, geolocated-only, bounding box (including antimeridian crossing), and limit capped at 100.
- Added the Cesium News workspace: source/publisher, source URL, reliability grade, language, event/publication/collection time, location status, filters for source/category/country/date and current globe viewport, plus map selection for geolocated items.
- Source URLs are restricted to HTTP(S); source/title/summary content is escaped before rendering. API access requires the existing OIDC bearer token. No ingestion/admin write actions are exposed.
- The feed only includes articles from active approved source endpoints. Actual coverage depends on the source registry and its licence/robots/policy approval; this does not mean all global news sources are already connected.
- Files: `src/satory/news_api.py`, `src/satory/main.py`, `frontend/src/news.ts`, `frontend/src/main.ts`, `frontend/src/style.css`, `tests/test_news_api.py`, `frontend/tests/news.spec.ts`.
- Branch `feature/reintegrate-global-statistics`, PR #2 remains Draft/open/unmerged.
- CI run #910 (`52793494322`) was in progress for the latest code head when this note was added. Earlier CI #892 failed: Ruff reported pre-existing import/line-length issues, and Playwright had stale selectors/fixtures. Do not claim a green CI until all jobs pass on the latest head. Live DB, OIDC and multi-source ingestion verification remain outstanding.

## Recorded article provenance edges — 30 December 2026

- Extended `GET /api/v1/news/events/{event_id}/coverage` to expose `provenance_edges` from the existing `osint.source_lineage` table.
- Edges are directed from the child publication to its recorded parent and include lineage type, method, confidence, timestamps, and available document/source metadata.
- Only explicit stored lineage rows are returned; event co-membership, exact hashes, and headline similarity do not create lineage edges. `origin_status` remains `unknown` because a stored relation is not independently verified proof of a canonical origin.
- Parent metadata is nullable when a parent raw object has no matching document version. The response is bounded to 200 edges; no recursive graph traversal is performed.
- Added API regression coverage for a recorded republication edge and a separate fake-connection result set for lineage queries.
- Commits: API `0ae3d3c8a65c0d94bb5c273defd2b05cf7befbc5`; tests `0bc54ac9f1a7d0671d8ef3fae6818b32e5aef64a`.
- CI #966 (`52818507226`) on exact head `0bc54ac9f1a7d0671d8ef3fae6818b32e5aef64a` is pending; no validation pass is claimed.
- Existing `satory_app` SELECT grant covers the source-lineage and document metadata tables; no new privilege grant or migration was required.

## Provenance parent-version deduplication — 30 December 2026

- The `source_lineage.parent_raw_object_id` may resolve to more than one document version. Replaced the direct parent-version join with a bounded `LEFT JOIN LATERAL` lookup selecting the newest captured version belonging to an active document.
- This prevents one recorded lineage relation from expanding into multiple duplicate API edges when a parent raw object is referenced by multiple document versions. Parent document/source metadata still requires active records.
- Regression test asserts the lateral lookup and deterministic latest-version ordering.
- Commits: query `74d284e2b53d55cd12a97fe4351a70593f20b92d`; test `a189860a2c1c1a7ca625731e329da63fe8489e79`.
- CI #969 (`52818953344`) is pending on exact head `a189860a2c1c1a7ca625731e329da63fe8489e79`; no pass claimed.

## Provenance response truncation signal — 30 December 2026

- Changed the lineage query to fetch at most 201 rows, return the first 200, and expose `provenance_edges_truncated` so clients can distinguish a complete short list from a capped result.
- Added a regression test with 201 lineage rows; it verifies the response remains capped at 200 and sets the truncation flag.
- Updated the README response contract. No schema changes, recursive traversal, or origin inference were introduced.
- Commits: API `761d89c66f618dd66f42319fd7b3bf012dc5bbe9`; test `55db2dddc422984d6a6391a0af728f4fb1797ed1`; documentation commit follows.
- Exact-head CI is running separately; do not claim validation until all required jobs pass.
- PR #2 remains Draft/open/unmerged.

## CI regression follow-up — 30 December 2026

- CI #972 (`52819209330`) found two failures in `tests/test_news_api.py`: the fake DB connection retained only the last SQL statement, while coverage tests assert details from both the publication query and the subsequent lineage query.
- Production code and query execution passed Ruff; the failing assertions were test-harness bookkeeping, not API behavior. The browser and frontend jobs passed; database verification was still running when the Python failure was inspected.
- Updated the fake connection to retain the complete SQL statement history, preserving existing assertions and allowing both queries to be inspected. Commit: `74996f16705da313f9d09387afe86a0ef12439c5`.
- A fresh exact-head CI run has not yet appeared; verify it before claiming the fix is green.
- PR #2 remains Draft/open/unmerged.
## Event coverage pagination and relation aggregation — 30 December 2026

- Changed event coverage to aggregate osint.event_documents relation types and maximum relevance per document version before applying the requested publication limit. Multiple relation rows can no longer consume the publication page or hide distinct publications behind the row cap.
- Fetches one extra unique publication to expose item_limit, items_truncated, and coverage_truncated. When truncated, source/publisher totals and duplicate/headline analysis describe only the returned subset; clients must not treat them as event-wide totals.
- Added regression coverage for the overflow signal, complete results, aggregated relation types, and unique-publication pagination.
- Updated README with the response semantics and partial-coverage caveat.
- Commits: API 8a7a54cd9e4c7517c0c1a4dfee95f7997c26290d; tests 9cf163d2a7777a94108d24e316f2abe2490bb001, 198a6d46f79a4087d847f4a98720741cb4ac9f37; README 905bb9d3146ae49769c91ab534d74f319aedea24.
- Exact-head CI has not yet been checked. Do not mark this increment validated until all required jobs pass.
- PR #2 remains Draft/open/unmerged.
- Follow-up: the aggregation CTE now filters to active sources and current active document versions before applying the cap, preventing stale/inactive links from consuming publication slots. Added SQL regression assertions. Commits: API 0bd83b2838457424044498197733dfc53f3631c2; test b64e99d6a008b0d2663c589effe0e0ce168c3c3f.
- CI run #978 (`52820129464`) was created for the previous documentation head; a new exact-head run is expected for the follow-up commits. Verify the final branch SHA before treating this increment as validated.
## News coverage provenance interface — 30 December 2026

- Added a dedicated typed coverage renderer for exact-content duplicate groups, probable headline candidates, and explicit source-lineage edges.
- The UI now distinguishes complete and truncated publication coverage and separately warns when the 200-edge provenance cap is reached. It explains that source/publisher counts apply only to the displayed subset when coverage is truncated.
- Recorded lineage confidence is labelled as confidence in the stored relation, not as a Satori truth or origin score. Probable headline matches are explicitly marked for manual review and are not presented as proof of common origin.
- Publisher-controlled titles, source labels, relation metadata and interpretation text are HTML-escaped. External links are restricted to HTTP(S), opened with noopener/noreferrer. Added browser regression coverage for warnings, duplicates, lineage display and hostile markup/URL rejection.
- Files: frontend/src/news-coverage.ts, frontend/src/news.ts, frontend/src/style.css, frontend/tests/news.spec.ts, README.md.
- Commits: renderer eb7ac606b4861104f22e6b61b73e1a8cb90bae9e; API wiring e49a80ceef12ba49e7238e76574fe2ae60ed7134; styles aa0785f09e3bae1a0c5d2358fa0fe26550d3e976; browser test 08a2142d6d02752c96d2141a5642f17f5e14f0ad; README 9dab726d6239e965ac0a0e211565480e56d582ee.
- Exact-head CI pending; no validation claim until all four required jobs pass. PR #2 remains Draft/open/unmerged.

## Явная область полноты анализа coverage — 30 декабря 2026

- API coverage теперь возвращает `analysis_scope` (`complete_event` или `returned_subset`) и булево `analysis_is_complete`. Это машинно-читаемый контракт: downstream-клиенты не должны угадывать полноту по тексту предупреждения.
- Frontend показывает отдельную метку «Анализ полного набора связей» или «Анализ только показанной части» и уточняет предупреждение о лимите без ложного впечатления, что известен общий объём публикаций за пределами страницы.
- Добавлены API-тесты для полного и ограниченного набора, обновлён Playwright fixture/assertion и README.
- Коммиты: API `96fcab71b3c695332a38661392491f456e69175d`; API tests `de05f34cef953aa76567bec1e342c7275c5d069c`; UI `059af73ca809b91f761aa72206c70af82d0b3958`; browser test `7b2da5f8be7e50c42905c12e6b733845d80e9ac7`; README `86e57d3832fae492b0eef6262d2d2a121862c271`.
- Проверка: CI #988 для предыдущего head `cc817226b3b1f416408e1dcf07f11941dcdc49d1` выполняется; Python и frontend уже прошли, browser и database ещё выполнялись. Новый exact-head CI для этих изменений должен пройти все четыре job; пока не считать изменения CI-проверенными.
- PR #2 остаётся Draft/open/unmerged.


## Пагинация event source coverage — 30 декабря 2026

- Добавлена bounded offset pagination: limit=1..100, offset=0..10000; сортировка имеет стабильный tie-breaker по ID документа.
- Пагинация выполняется в отдельном CTE после агрегации relation rows, поэтому несколько типов связи не расходуют slots. Внешний LEFT JOIN сохраняет валидный пустой ответ для существующего события при offset за концом списка.
- Ответ содержит page_offset и next_offset. Любая страница с offset > 0 помечается как частичный срез, даже если это последняя страница; первая страница полна только когда нет следующей.
- UI получил кнопки «Предыдущая страница» / «Следующая страница»; каждый переход сохраняет корректную маркировку полноты анализа. Добавлены API и Playwright проверки.
- Коммиты: API 9ff3c383f2e9abf0834e35a0a6664205d84b56e2, UI renderer e56b2ddd22871dc1472d415e4aab2e41ce617bb6, UI wiring 9f81e96e28d2661f56a049514531e84d4bae1256, API tests dd55a7381c9e8ff3c51f1833cb724e8d5f9d40f9, browser tests 14d86939191644bff900fdd7a0e27bf4f5f7ab09, styles 519b91b78277079b58c4161d98c5108460f77abd, README 3e878ccda44def1e155663e99be508066b1a3143; follow-up CTE/signature/fake-test fixes 20b19b84e7212ab1d4343c65c7e2b3abf8c2016d, 803adc780fb903311ab472d7627fa29664aaf88b, 2b994692a45b41456030390174cd42acd8631f33.
- Проверить exact-head CI на текущем SHA; пока не считать блок валидированным. PR #2 остаётся Draft/open/unmerged.

- Финальная регрессия границы offset > 10 000 возвращает HTTP 422; commit dc269c654821c91c6a503a488e3ec72d28b4688b. Exact PR head на момент записи: dc269c654821c91c6a503a488e3ec72d28b4688b; GitHub не вернул workflow run для этого SHA, поэтому CI status остаётся unverified.


## Явный диапазон страниц coverage — 30 декабря 2026

- В интерфейсе источников события теперь явно отображается диапазон публикаций на текущей странице и номер страницы. Счётчик переименован в «На странице», чтобы не создавать впечатление, что API знает общее число публикаций за пределами текущего среза.
- Для пустой страницы выводится отдельное сообщение; логика API и маркеры полноты анализа не менялись.
- Добавлены Playwright assertions для диапазона и номера страницы. Проверка exact-head CI ожидается; до её завершения не считать изменение валидированным.
- PR #2 остаётся Draft/open/unmerged.


## API-owned previous-page navigation — 30 December 2026

- Event coverage now returns `previous_offset` (`null` on the first page, otherwise the previous bounded page start) alongside `page_offset` and `next_offset`.
- The News UI consumes the API-provided offset instead of reconstructing it from the page limit. This keeps navigation tied to the server pagination contract.
- Fixed the exact-head Ruff E501 failure in `news_api.py` by formatting the analysis-scope expression across lines.
- Added API assertions for first/later page offsets and a browser-renderer regression for empty later pages, previous-page navigation and absence of a next-page control.
- Validation is pending a fresh exact-head CI run; previous CI #1002 failed at Ruff before pytest, while browser, frontend and database jobs passed.


## Global statistical provider inventory — 30 December 2026

- Added `src/satory/statistical_catalog.py`, a typed, immutable and filterable inventory of official international and national statistical providers.
- Catalogued existing provider families (World Bank, Eurostat, FRED, IMF, OECD, UNdata and CKAN) and added discovery records for ILOSTAT, FAOSTAT, WHO GHO, UNESCO UIS, UNCTAD, UNEP, IEA, ONS, Statistics Canada, ABS, INE Spain, Stats NZ and Ukraine's State Statistics Service.
- Each record captures publisher, geographic scope, subject domains, access method, format, endpoint (when established), documentation, authentication expectation, integration readiness and caveats.
- Candidate and review-required entries are discovery metadata only; they do not enable ingestion or bypass source-policy review. Entries without a confirmed machine endpoint deliberately keep `endpoint_url=None`.
- Added focused tests for metadata integrity, HTTPS links, region/domain/status filtering, search and candidate-state separation.
- Commits: catalog `080eba04a857e8e43776c7ce3891d4fb6975d70c`; tests `e7be57ad8af850e99b9456548df7e60e0273116a`; README `f7415762b7c008ca951643b97cd59723e0d69d0c`.
- Exact-head CI must be checked before claiming validation. PR #2 remains Draft/open/unmerged.

- Follow-up formatting commit: `ac2eadee28b3a54761c46aa26f2157b6c6729a97` (Ruff line-length compliance).

- Endpoint cross-check: corrected the IMF, OECD and UNdata API roots in the catalogue to match the base URLs used by the existing clients (`sdmxcentral.imf.org/sdmx/v2`, `sdmx.oecd.org/public/rest`, and `data.un.org/legacy/ws/rest/data`). Commit: `aa38d52337d7d6bb6e06ebec19a76d0d3ab9f26b`.


## ILOSTAT adapter and WHO endpoint review — 30 December 2026

- Added `src/satory/ilostat.py`: bounded read-only ILOSTAT SDMX CSV client with explicit flow/key/provider selection, optional time bounds, maximum observations/bytes, fixed HTTPS host, DNS pinning, redirect rejection and typed fetch errors.
- Added `tests/test_ilostat.py` covering CSV normalization, empty values, malformed/duplicate headers, row and byte limits, query construction, selector validation, redirects and error handling.
- ILOSTAT remains `candidate`: a client exists, but source-policy approval and persistence mapping are still pending; no endpoint is enabled automatically.
- WHO GHO legacy OData was downgraded to `review_required` and its legacy API endpoint removed from the active catalogue because WHO says the endpoint is deprecated and directs users to the newer World Health Data Hub/xMart API. Do not integrate the legacy endpoint.
- Official references: ILO SDMX REST API guide (https://www.ilo.org/resource/other/ilostat-sdmx-user-guide), production base URL https://sdmx.ilo.org/rest; WHO legacy/deprecation notice (https://www.who.int/data/gho/legacy?target=DATASOURCE), WHO xMart OData documentation (https://extranet.who.int/xmart4/docs/xmart_api/use_API.html).
- Commits: ILOSTAT client `00d4bbae893a2d42b3549b46e08961427957e093`; tests `6cf108d9a35e3847f78a687bdec4bbb310455653`; identifier fix `9e7ce38d97acf46da1378b89f8df623302a7b387`; catalog correction `257c3b5cd05c4719ac799571f68c97787807c73d`; final formatting and readiness notes `598ec2af23a17fecb0ec634d51ddc032c589efbb`, `e24a1dd05d2843fc2a339a197673ce62d82c4150`.
- Tests have not been executed in this environment. Exact-head CI must pass before validation claims. PR #2 remains Draft/open/unmerged.

- Follow-up commits: identifier/format fixes `9e7ce38d97acf46da1378b89f8df623302a7b387`, `598ec2af23a17fecb0ec634d51ddc032c589efbb`; catalog endpoint/readiness corrections `e24a1dd05d2843fc2a339a197673ce62d82c4150`; explicit ILOSTAT/WHO readiness regression test `fa758bac2931688bb2761990b53c0d3a7f73c0bb`.


## ILOSTAT endpoint allowlist and FAOSTAT API refresh — 30 December 2026

- Fixed an integration gap: `PostgresIngestionRepository.get_enabled_endpoint()` previously excluded `ilostat_sdmx_csv` from its accepted endpoint formats, so the worker route could not be reached from a configured endpoint. Added the format to the repository allowlist and a focused fake-engine regression test verifying the SQL filter and mapped endpoint.
- ILOSTAT SDMX period handling now includes semi-annual `YYYY-S1` / `YYYY-S2` in both client validation and canonical period bounds. Added client and normalizer tests for both half-years.
- Updated the provider catalog: ILOSTAT is still a candidate, but its bounded client and canonical adapter are now wired; FAOSTAT's endpoint/auth metadata now reflects the 2026 API portal (`https://faostatservices.fao.org/api/v1`, bearer token, JSON/CSV) rather than the retired FENIX URL.
- README documents the current readiness gate. FAOSTAT remains discovery-only: no token, credentials, endpoint, or ingestion was added. Its API requires bearer authentication and domain-scoped queries; bulk archives are very large and terms require dataset-level review.
- Official references: ILOSTAT SDMX guide (10 Dec 2024) and API Swagger; FAOSTAT API reference and FAO launch note (13 Apr 2026).
- Validation: focused regression tests added; not executed in this environment. Exact-head GitHub Actions status must be checked before claiming CI validation. A live ILOSTAT sample could not be fetched through the available web retrieval path, so no live provider round-trip is claimed.


## FAOSTAT bounded transport client — 30 December 2026

- Added `src/satory/faostat.py`: fixed-host HTTPS client with public DNS pinning, redirects disabled, environment proxy trust disabled, bearer auth passed only at call time, and no credential persistence/logging.
- Requests require an explicit domain and accept bounded `area`, `year`, `item`, and `element` code filters (up to 50 each). CSV responses are capped at 20 MiB and 10,000 rows; malformed/duplicate headers and oversized responses fail closed. Bulk archives are not implemented.
- Added `tests/test_faostat.py` for CSV/dimension preservation, duplicate headers, authentication, bounded filter query, invalid selectors and response-size limits.
- Updated catalogue readiness and README: client transport exists, but canonical adapter and worker dispatch are not yet wired. FAOSTAT remains candidate-only; no source is enabled and no license is inferred.
- Validation: tests were added but not executed in this environment; exact-head CI must be checked. No live FAOSTAT request was made and no token was available or requested.


## FAOSTAT canonical adapter and worker integration — 30 December 2026

- Added `src/satory/faostat_service.py`: normalizes FAOSTAT annual domain rows into the existing `UNDataResult`/`UNDataObservation` shared schema. Item + element form the indicator key; area, item, element, year and other returned dimensions are retained, with flags/notes preserved as attributes.
- Added annual-period validation and finite Decimal parsing. Invalid years, non-numeric values, non-finite values and empty responses fail closed.
- Added `FAOSTATIngestionService`: validates explicit domain and bounded dimension filters, performs current reviewed-policy preflight before network access and raw object storage, persists via the shared immutable snapshot repository, and records fetch-run success/failure.
- Wired `faostat_csv` into the ingestion endpoint allowlist and worker dispatch. Added `SATORY_FAOSTAT_API_TOKEN` as a worker-side `SecretStr` setting; it is passed in memory only and is not part of endpoint config or logs.
- Extended shared persistence metadata with the FAO publisher identity and FAOSTAT API CSV format.
- Added `tests/test_faostat_service.py` for dimension-preserving normalization, annual periods, numeric validation, policy denial before fetch/storage, missing-token failure, and successful shared-repository handoff.
- FAOSTAT remains candidate-only. No source row is activated, no schedule is enabled, and dataset-specific licensing/reuse review remains mandatory.
- Tests have not been run in this environment; verify Ruff/pytest and exact-head CI before considering this increment validated. No live API request was performed.

- Compose follow-up: passed `SATORY_FAOSTAT_API_TOKEN` only into the worker service (not the API container); added a settings regression proving the token is optional and represented as a masked `SecretStr`. Compose rendering and tests await exact-head CI.


## FAOSTAT CI lint correction — 30 December 2026

- PR CI run 52827730663 (run #1053) exposed 13 Ruff errors after the FAOSTAT canonical adapter was integrated. The Python job stopped before shell syntax and pytest; frontend passed, while browser and database jobs were still running.
- Findings were limited to line length in the FAOSTAT transport/service/catalogue and service tests, plus import ordering in `tests/test_faostat.py`.
- Fixed the flagged formatting and import order in commits `9da752ab32557cd811d0aaefaf3ace2b30693580`, `ea9e421be915d77d55c1aa32be38c7fcbb5d0bd2`, `fe033006878c429fdef5be71a3829d95659d6ab9`, `dcd4795e73c31df8f97d05204e9e0199c6e08b84`, `e9254dfcb807a5d33785ace21d5e3bab586c2cf9`, and `1e74ce068803e2e7c9355bac3f039ee2f0996a84`.
- A new exact-head PR workflow run has not yet appeared for head `1e74ce068803e2e7c9355bac3f039ee2f0996a84`; no lint/test pass is claimed. CI workflow supports `pull_request` and manual dispatch; the available GitHub connection does not expose a workflow-dispatch action.
- PR #2 remains open, Draft, and unmerged.


## FAOSTAT exact-head CI lint follow-up — 30 December 2026

- CI run #1057 (`52828315429`) on PR head `2a2dc08e729b8d7988b7b04d721846545a95529f` failed only in the Python Ruff step: `I001` in `tests/test_faostat.py` and `E501` in `tests/test_faostat_service.py:206`. Python tests were skipped after lint failure; frontend, browser and database jobs passed.
- Corrected the test import ordering and split the long fake-dependency assignment into separate statements. No production behavior or source activation changed.
- A fresh exact-head CI run is required to validate Ruff and pytest. The workflow has `pull_request` and `workflow_dispatch` triggers; the connected GitHub integration does not expose manual workflow dispatch.
- PR #2 remains open, Draft, and unmerged; FAOSTAT remains candidate-only and disabled pending source-policy and dataset-reuse review.


## FAOSTAT Ruff import-order retry — 30 December 2026

- CI #1058 (`52829325104`) failed only in Python Ruff: `I001` remained in `tests/test_faostat.py`; the earlier correction had reversed the two project imports. Browser, frontend and database jobs passed. Python pytest was skipped after lint failure.
- Corrected the import order to Ruff's exact requested order (`satory.faostat` before `satory.ingestion.models`). A fresh exact-head CI run is required; no Python test pass is claimed yet.
- PR #2 remains open, Draft and unmerged. FAOSTAT remains candidate-only.


## FAOSTAT Ruff import-block follow-up — 30 December 2026

- CI #1059 (`52831477520`) passed database, browser and frontend jobs, but Python failed at Ruff I001 in `tests/test_faostat.py`; pytest was skipped.
- Ruff's diagnostic only identified the import block, not a production-code issue. Reworked the test to import the FAOSTAT module through the package namespace, avoiding the prior two direct-import arrangement. Commit: `4eae17ddafe248e644d040c36a1d9e660b7af836`.
- The new exact-head CI has not appeared yet. No Ruff or pytest pass is claimed for the latest correction.
- FAOSTAT remains candidate-only; no endpoint activation or schedule was added. PR #2 remains open, Draft and unmerged.


## FAOSTAT worker dispatch regression — 30 December 2026

- Extended the shared provider-dispatch regression matrix to include `faostat_csv`, checking that FAOSTAT routes to its dedicated service rather than the generic fallback.
- Commit: `2498051dbbdd491aef7a5a46167cebe742bff1f2`.
- This is a focused test-only change; FAOSTAT remains candidate-only and disabled pending source-policy and dataset-reuse review. Exact-head CI remains pending.


- Follow-up test review found the new `faostat_csv` case also needed to be present in the service fixture map (not only the parameter list). Added it in commit `23b8428bb3e3b832e19531706bd5c11942e721d2`; exact-head CI is still pending.



## Satori Shade security audit — first remediation batch (31 December 2026)

- Rechecked the independent audit against current PR #2 head `52867ceaee6de062874f968903e95d22f572cacd`. The USTAR archive writer is already corrected to `mode="w", format=tarfile.USTAR_FORMAT`; that finding is not a current defect.
- Replaced the split Redis `SET NX PX` + `INCR` lease acquisition with one Lua operation that allocates the epoch only after confirming the lease key is free. Lease values now bind the random owner token to its epoch; renew, ownership checks and release compare that complete value. Ownership checks also require at least 5 seconds of remaining TTL.
- Gave each session lease its own fencing counter (`:session:{digest}:fence`) instead of sharing the controller counter. Added/updated regression tests for atomic acquisition, ownership and distinct fencing domains.
- Changed Compose Redis to AOF persistence (`appendfsync everysec`), `noeviction`, and a persistent `/data` volume. Redis write failures under memory pressure remain fail-closed; production monitoring/capacity planning is required. AOF everysec is not a substitute for a durable fencing authority during asynchronous Redis failover.
- Commits: `f7a968ef5fd270ec235a975f70f90081992addda`, `147bf94c0546b9566a5482e19dd201dfb08402de`, `cc11991166a335ab997073ae7d5645805bb2e226`, `ba48e786f4726f1ae945d28ff664a05c9b6b9757`.
- Exact current PR head: `ba48e786f4726f1ae945d28ff664a05c9b6b9757`. GitHub returned no workflow runs or status checks for this exact head; tests have not been executed locally. Do not mark this batch CI-validated.
- Still open: true Docker-boundary fencing proxy; independent non-label-derived browser control secret; Janitor/session-operation mutual exclusion and bounded revoke drain; rollback/reconciliation; Docker ID-based CAS and inventory quarantine; readiness lease checks and other medium-priority hardening. Keep one controller replica; do not claim that Redis-side fencing closes Docker TOCTOU.
- PR #2 remains open, Draft, and unmerged.
