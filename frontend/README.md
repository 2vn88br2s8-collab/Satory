# Satori 3D Globe

Initial CesiumJS frontend for Satori.

## Run locally

```bash
cd frontend
npm install
npm run dev
```

Open the Vite URL shown in the terminal (normally http://localhost:5173).

## Implemented

- Interactive CesiumJS WGS84 globe, OpenStreetMap imagery and optional Cesium World Terrain.
- Accessible layer navigation with category accordions, instant search, active-layer filtering, selected-layer count and a responsive mobile drawer.

- Information layers are grouped into natural processes and safety; economy and resources; government and society; plus a separate planned-layer catalogue.
- The analytical workspace supports semicolon-delimited observations and filters by category, region, source, confidence threshold and period range.
- Standard indicators: count, sum, arithmetic mean, median, minimum, maximum, population standard deviation, coefficient of variation, change rate, CAGR, moving average and z-score.
- Domain formulas: population density, GDP per capita, CPI inflation, trade balance, energy-import dependency, HHI market concentration, unemployment rate, public debt-to-GDP, fiscal balance-to-GDP and crude mortality rate. Each result displays its equation and a short interpretation.
- Formula outputs are calculations over user-entered observations or parameters, not claims that live global datasets have already been connected. Check source definitions, units, period alignment and comparability before interpreting results.

- USGS all-hour earthquakes and NWS active weather warnings.
- Industrial facilities from OpenStreetMap Overpass, queried by current globe viewport.
- Global critical-mineral deposits, mines and districts from the USGS ArcGIS feature service.
- World Bank special economic zone point layer (586 records in the published 2021 dataset).


- The News workspace reads the active source registry's ingested article versions through the authenticated `/api/v1/news/events` endpoint. It supports text, event category, country, date-range and geolocation filters, and displays publisher, source link, reliability grade, publication/collection time and available location precision.
- News articles remain visible even before event extraction or geocoding; map navigation is enabled only when a linked event has a validated PostGIS geometry. The feed does not invent coordinates from article text.
- The news API is read-only and returns only articles from active sources. It does not bypass source licensing, access controls or ingestion policy. Coverage depends on which RSS/Atom/API endpoints have been approved and activated in Satori's source registry.

## Data quality and coverage

- OpenStreetMap industrial tagging is uneven by country. The industrial layer loads only at regional zoom (viewport no wider/taller than 18 degrees); ways/relations are represented by their centre point.
- The USGS critical-minerals dataset covers selected mines, deposits, districts and regions for 22 mineral groups, using mostly 2017-era source information. Locations can be approximate; it is not a complete current inventory.
- The World Bank SEZ dataset is a 2021 point inventory of 586 researched zones. The World Bank catalog describes it as a subset of an estimated 3,500–4,000 global zones; markers are representative points, not legal boundaries.
- Public providers may be rate-limited, delayed or unavailable. Production should move requests behind cached Satori ingestion/API and preserve source, version, licence, observation date, location precision and geometry provenance.

## Limitations

- The browser client is integrated with the authenticated Satori OSM API. A real provider login still requires deployment-specific OIDC configuration, redirect registration, a provisioned Satori user, and a live end-to-end check.
- NWS is US-only and reports weather warnings, not air-raid alerts.
- Cesium World Terrain depends on Cesium ion access and quotas; the globe remains usable without it.
- OpenStreetMap tile usage policy and attribution apply.
- Never put provider secrets in frontend code. Paid archive orders and tasking require backend handling and explicit user confirmation.
- Government institutions: viewport-bounded OpenStreetMap offices, government bodies, town halls, courts, police/fire stations and diplomatic missions.
- Places and landmarks: viewport-bounded OpenStreetMap attractions, historic sites, museums, public amenities, parks, natural landmarks, airports, railway stations and civic venues.

## Wikimapia-like place discovery

- The first place-discovery implementation uses OSM feature tags and named POIs; OSM object IDs link to their source records and available names, descriptions, Wikidata IDs, websites and addresses are exposed in Cesium feature details.
- Wikidata SPARQL is a complementary entity/authority enrichment source, not a complete POI map. It can add multilingual labels, official websites and linked identifiers when integrated through a cached backend.
- Wikimapia has a documented API with bounding-box search, place geometry/polygons, categories and descriptions. Its API documentation states free access is for non-commercial use with attribution and requires an API key. Do not enable it for a commercial deployment until the applicable licence and terms are reviewed; keep its key server-side.
- The public Overpass endpoints are best-effort community services, not production SLAs. Production use should proxy/cache queries via Satori ingestion and apply provider usage limits.

## Global public telephone directory

- Added a separate Cesium layer for publicly listed organization/business phone numbers in the current region.
- The prototype queries OpenStreetMap Overpass for named objects carrying `phone` or `contact:phone`, then retains public POIs (amenity, shop, office, tourism, healthcare, craft, public transport, government, diplomatic, industrial, power, airport or railway categories) and excludes residential building tags.
- Feature details preserve the raw number, contact number, fax where tagged, object name, category, address, source object ID and OSM URL. The number is not silently reformatted or assigned a guessed country code.
- OSM phone tagging recommends international-format numbers where possible. OSM's contact tagging guidance says contact data belongs on POIs, not private addresses.
- Wikidata phone number property P1329 is a complementary enrichment source. It is not complete and can include sensitive personal values; import only organization/facility records, with a valid reference and public source context.
- No single authoritative worldwide phone directory exists. National sources must be inventoried country by country: official government/municipal directories, regulator and emergency-service directories, public business registers, health/education facility registers, and public utility/service directories. Each adapter must retain source URL, country, licence, retrieval time, update cadence and source record ID.
- Bulk Wikidata extraction should use dumps or bounded cached backend jobs rather than large unbounded SPARQL scans. Never scrape services whose terms prohibit reuse (e.g. consumer map/search directories) or bulk personal subscriber listings.
- Production needs a backend proxy/cache or self-hosted OSM regional extracts; public Overpass is best-effort and not a global bulk-download API. Add E.164 validation with country context and keep original source text alongside normalized values.
- Scope excludes private residential subscriber listings and personal contact details of individuals; only organization/business/public-service POIs are in this layer.


### Individual contact numbers — lawful expansion

The directory architecture may include individual personal numbers, but not merely because a number is visible on a webpage. Accept an individual record only when the source and applicable jurisdiction establish a valid publication/reuse basis, such as documented opt-in consent for this directory and its purposes, or a specific statutory/public-register disclosure rule that permits this reuse. A source's public visibility is not itself a licence or lawful basis.

- Separate individual records from organization/POI contacts; never attach an individual's number to a home coordinate or infer a person's residence.
- Require a source record URL, source licence/terms, country/jurisdiction, collection date, purpose, lawful-basis code, evidence reference (consent receipt or statute/register clause), publication scope, and review/expiry date before ingestion.
- Provide notice, access/correction/deletion/objection and withdrawal workflows where applicable; suppress promptly when consent is withdrawn or the source/legal basis expires. Keep an auditable minimal suppression token so removed records are not reimported.
- Do not scrape social profiles, leaked datasets, breach dumps, messaging apps, private directories or data broker lists without explicit reuse rights and a valid legal basis. Never seek or ingest minors' personal numbers absent legally valid guardian authorization and a clear necessity.
- Non-commercial purpose is not a blanket lawful basis. Apply jurisdiction-specific review before activating each national personal-directory source.


## Browser OIDC configuration

The browser sign-in uses Authorization Code + PKCE (S256); it does not embed a client secret or persist bearer tokens in local storage. The four OSM layers call the authenticated Satori API (`GET /api/v1/map/osm`) with the in-memory bearer token. Configure these Vite build-time variables:

- `VITE_OIDC_ISSUER`: exact issuer identifier from the provider's discovery document.
- `VITE_OIDC_CLIENT_ID`: public SPA client ID.
- `VITE_OIDC_AUDIENCE`: API resource/audience sent as the OAuth `resource` parameter; it must match `SATORI_OIDC_AUDIENCE` on the API.
- `VITE_OIDC_REDIRECT_URI`: optional exact callback URI; defaults to the current origin and path.

Register the exact redirect URI and enable Authorization Code with PKCE (S256) for a public client at the identity provider. Configure the API with `SATORI_OIDC_ISSUER`, `SATORI_OIDC_AUDIENCE` and `SATORI_OIDC_JWKS_URL`; issuer and audience must match the frontend/provider token. The API verifies signature, issuer, audience and required claims, then checks that the subject is provisioned and active in Satori. For a separate frontend/API origin, set `SATORI_CORS_ALLOWED_ORIGINS` to a JSON array of exact origins (for example `["https://app.example.com"]`); wildcard origins are rejected. The API allows only GET and the `Accept`/`Authorization` headers. Prefer same-origin reverse proxying. In local development, Vite proxies `/api` and `/health` to `http://127.0.0.1:8000`; start the backend on that address. `VITE_SATORI_API_BASE_URL` is optional and should be used only with an explicitly configured API CORS origin. Tokens stay in memory and are not persisted. A 401 clears the local token and prompts sign-in again; a 403 indicates the identity is not provisioned/authorized. Do not expose the OSM API without bearer authentication.


## Anonymous community and product feedback

- Open **Сообщество** in the top bar to view approved public threads, post anonymously, comment, or report a thread.
- New threads and comments are submitted as pending and are not shown publicly until approved by a platform moderator.
- The feedback tab accepts bug reports, ideas and general feedback. It returns a submission reference in the UI; no contact details are required.
- The moderation tab calls the authenticated platform-admin API and remains fail-closed for ordinary users and workspace administrators. It provides queues and approve/hide/remove, report triage and feedback triage actions.
- Guest session tokens are kept in the current page's memory and sent only to Satori API endpoints. They are not persisted in local or session storage.
- User-generated text is escaped before rendering. Uploads are not implemented and remain disabled.
- Configure the API's community session secret, Redis, OIDC and verified platform-admin UUID allowlist before deployment. The admin allowlist is intentionally empty by default.
- Browser coverage is in `tests/community.spec.ts`. Run `npm run build` and `npm run test:browser` from this directory.


### Fact-check search

- Authenticated read-only search via Google Fact Check Tools Claim Search API (`ClaimReview`). The API aggregates reviews from participating independent publishers; users can filter by publisher domain and language.
- Configure `SATORI_GOOGLE_FACT_CHECK_API_KEY` in the server environment. The key is passed only to the API container and never to the browser. The endpoint returns each publisher's original rating and review URL; Satori does not synthesize a unified verdict. No matching review means only that none was found in this index.
- Search endpoint: `GET /api/v1/fact-check/search`. ClaimReview coverage depends on participating publishers and their markup; it is not a complete index of every fact-check organization.


- Each news event can open a source-coverage view through authenticated read-only `GET /api/v1/news/events/{event_id}/coverage`. It lists currently linked publication versions, publisher/source provenance, publication time, relation types and link relevance; repeated relation rows for one publication are deduplicated.
- Coverage counts distinguish publications, registered sources and publishers. These are reach/diversity indicators only: multiple outlets may republish one origin, and source count is not evidence of truth or independent corroboration. The endpoint does not infer new event links or persist new claims.

- Event coverage now groups exact extracted-content matches using the existing SHA-256 fingerprint in `osint.article_fetch_results`. Groups report publication/source/publisher counts and the matching method; they explicitly keep `origin_status: unknown`. An exact match is not proof of syndication or a common original source, and records without an available extracted-content fingerprint remain unclassified.


## Naming compatibility

Product-facing references use **Satori**. The API accepts canonical `SATORI_*` settings and retains `SATORY_*` aliases for existing deployments; use the canonical prefix for new configuration. The `satory` database, role, and raw-storage identifiers remain legacy infrastructure names and are not renamed by the Python package migration.


## Satori Shade landing preview

Open `/shade` in the frontend to view the separate, mobile-first Satori Shade concept: the night-side Earth, golden atmospheric halo, orbital mark, product tagline and onion-address field. The route does not boot the Cesium intelligence workspace.

The address field validates a v3 `.onion` hostname for the visual prototype only. It does not open a remote browser or create a Tor session. The Shade browser runtime and enforced Tor-only egress are not implemented yet; the UI deliberately reports that browsing is unavailable rather than implying a connection exists.
