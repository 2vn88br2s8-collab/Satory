# Global data-source catalogue

Research baseline: 29 December 2026. Listing a provider does not mean it is integrated, live-verified, or cleared for redistribution. Before activation, record licence, attribution, coverage, update cadence, latency, quotas, credentials, and allowed operations.

## 1. 3D globe and terrain

| Provider | Access | Coverage / use | Caveats |
|---|---|---|---|
| [CesiumJS](https://cesium.com/platform/cesiumjs/) | Apache-2.0 | Recommended WebGL 3D WGS84 globe; terrain, imagery, 3D Tiles | Rendering engine, not a data licence. |
| [Cesium World Terrain](https://cesium.com/platform/cesium-ion/content/cesium-world-terrain) | Cesium ion token | Global elevation mesh | Resolution varies substantially by region; account/quotas apply. |
| [OpenStreetMap](https://www.openstreetmap.org/copyright) | Public tiles / self-host | Basemap | Attribution and tile usage policy apply; production may need a tile provider or self-hosting. |
| [NASA GIBS](https://nasa-gibs.github.io/gibs-api-docs/access-basics/) | Public WMTS/WMS | Time-enabled Earth observation visual layers | Visualization, not raw archive. |
| [GEBCO](https://www.gebco.net/) | Public grids | Global bathymetry | Check product licence and attribution. |
| [Copernicus Data Space](https://dataspace.copernicus.eu/) | APIs / downloads | DEM and Earth observation products | Product-specific resolution and terms. |

## 2. Soil, geology, land and water

| Provider | Access | Data | Caveats |
|---|---|---|---|
| [ISRIC SoilGrids](https://docs.isric.org/globaldata/soilgrids/) | WMS, WCS, WebDAV | 14 soil properties, 250 m global predictions, six depth intervals | REST API is currently paused; use documented WMS/WCS/WebDAV. Uncertainty layers exist; CC BY 4.0. |
| [ISRIC OGC services](https://maps.isric.org/) | WMS/WCS | SoilGrids and raster/vector layers | Preferred integration route while REST is paused. |
| [FAO FAOSTAT](https://www.fao.org/faostat/) | API / downloads | Agriculture, land use, food and water statistics | Statistical data, not a live soil raster. |
| [FAO WaPOR](https://www.fao.org/in-action/remote-sensing-for-water-productivity/en) | API / products | Evapotranspiration, biomass, water productivity | Regional coverage and resolution vary. |
| [OneGeology](https://portal.onegeology.org/) | OGC services | Geological map services | National contributions differ in scale and completeness. |
| [Global Lithological Map](https://www.geo.uni-hamburg.de/en/geologie/forschung/geochemie/glim.html) | Public dataset | Global lithology | Reference dataset, not live monitoring. |
| [HydroSHEDS](https://www.hydrosheds.org/) | Downloads / services | Rivers, basins, flow direction, lakes | Check product licence. |
| [JRC Global Surface Water](https://global-surface-water.appspot.com/) | Earth Engine / downloads | Surface-water occurrence and change | Historical remote-sensing product. |
| [Copernicus Land Monitoring](https://land.copernicus.eu/) | APIs / downloads | Land cover, vegetation, imperviousness | Collection-specific terms and resolution. |

## 3. Weather: multiple independent providers

Keep provider-specific forecasts and observations separate. Compare model, issue time, valid time, grid resolution, ensemble spread, and observed-vs-forecast status.

| Provider | Access | Main strengths | Caveats |
|---|---|---|---|
| [Open-Meteo](https://open-meteo.com/en/docs) | REST API | 30+ models, forecasts, history, model selection | Free non-commercial; commercial use needs appropriate plan/licence. |
| [NOAA/NWS](https://www.weather.gov/documentation/services-web-api) | REST API | US forecasts, observations, watches and warnings | US jurisdiction; open data, cache-aware. |
| [NOAA NOMADS](https://nomads.ncep.noaa.gov/) | Public GRIB/model data | GFS, GEFS and operational model output | More engineering; preserve native model provenance. |
| [ECMWF Open Data](https://www.ecmwf.int/en/forecasts/datasets/open-data) | Public datasets | IFS/AIFS forecast products | Open subset; availability and licence apply. |
| [Meteomatics](https://www.meteomatics.com/en/weather-api/) | Commercial REST | Multi-model global weather, observations, history, many parameters | Paid; useful independent comparison. |
| [Meteoblue](https://www.meteoblue.com/en/weather-api) | Commercial API | Multi-model forecasts, maps, warnings | Plan-specific quotas/terms. |
| [Tomorrow.io](https://www.tomorrow.io/weather-api/) | Commercial API | Forecasts, nowcasts, weather layers and alerts | Verify plan and redistribution rights. |
| [DWD Open Data](https://opendata.dwd.de/) | Public downloads | German/European observations and model products | Strong regional complement. |
| [UK Met Office DataHub](https://datahub.metoffice.gov.uk/) | API | UK and global forecast datasets | Registration and plan limits. |
| [Météo-France](https://portail-api.meteofrance.fr/) | API portal | French observations, forecasts and warnings | Registration and product-specific terms. |
| [JMA](https://www.jma.go.jp/jma/en/Activities/) | Public data | Japan forecasts, warnings, typhoon and seismic context | Mixed machine-readable/published formats. |
| [EUMETSAT Data Store](https://data.eumetsat.int/) | API / downloads | Satellite-derived atmosphere, cloud, ocean and land products | Observation complement to NWP. |

## 4. Satellite imagery: open archive and paid acquisition

Separate catalogue search, archive ordering, new tasking, processing and delivery. Any paid tasking/order must require explicit confirmation with quote, AOI, time window, cloud constraints, licence and delivery estimate.

| Provider | Access | Archive / tasking | Caveats |
|---|---|---|---|
| [Copernicus Data Space](https://dataspace.copernicus.eu/analyse/apis) | STAC, OData, Sentinel Hub, openEO | Sentinel-1 SAR, Sentinel-2 optical, Sentinel-3/5P | Open quotas plus commercial extensions. |
| [NASA Earthdata CMR](https://cmr.earthdata.nasa.gov/search/site/docs/search/api.html) | REST + STAC | NASA/partner EO catalogue | Asset access varies; some collections require Earthdata Login. |
| [NASA GIBS](https://nasa-gibs.github.io/gibs-api-docs/access-basics/) | WMTS/WMS | Rendered imagery and time-enabled layers | Visualization, not raw scenes. |
| [USGS Landsat](https://www.usgs.gov/landsat-missions/spatiotemporal-asset-catalog-stac) | STAC / cloud assets | Landsat archive and COGs | Product access differs by collection. |
| [Planet](https://docs.planet.com/develop/apis/tasking/) | Commercial API | Archive and high-resolution tasking | API key and contract; tasking orders can be managed programmatically. |
| [Airbus OneAtlas](https://api.oneatlas.airbus.com/getting-started/apis-overview/) | Commercial API | Pléiades Neo/Pléiades/SPOT archive, pay-per-order, tasking, radar and DEM | Account/contract; quotation, order and delivery workflows. |
| [Vantor (formerly Maxar)](https://developers.maxar.com/docs/) | Commercial APIs | Stream/order archive, tasking, monitoring and analytics | Customer account and provisioned services. |
| [BlackSky](https://www.blacksky.com/) | Enterprise services | High-revisit imagery and analytics | Obtain current developer docs and contract terms. |
| [SkyWatch](https://www.skywatch.com/) | Commercial platform/API | Multi-provider discovery and ordering | Verify underlying provider coverage and resale terms. |
| [UP42](https://up42.com/) | Commercial API/platform | Multi-provider imagery and processing | Account and provider-specific licences. |

## 5. Natural hazards and environment

| Provider | Access | Layers |
|---|---|---|
| [USGS Earthquake Feeds](https://earthquake.usgs.gov/earthquakes/feed/v1.0/) | Public GeoJSON | Global earthquakes, magnitude, depth, time and location |
| [GDACS](https://www.gdacs.org/gdacsapi/swagger/index.html) | Public API / feeds | Earthquakes, cyclones, floods, volcanoes and disaster alerts |
| [NASA EONET](https://eonet.gsfc.nasa.gov/docs/v3) | Public REST | Fires, storms, volcanoes, floods, ice and other curated natural events |
| [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/api/) | Free MAP_KEY / API / WMS | MODIS/VIIRS active fires and thermal anomalies |
| [Copernicus EMS](https://emergency.copernicus.eu/) | Public products | Floods, fires, earthquakes, storms, damage and rapid mapping |
| [NOAA NHC](https://www.nhc.noaa.gov/) | Public feeds / GIS | Tropical cyclones and advisories |
| [NOAA Tsunami Warning Centers](https://www.tsunami.gov/) | Public warnings | Tsunami alerts and bulletins |
| [Smithsonian Global Volcanism Program](https://volcano.si.edu/) | Public reports | Volcano activity and eruption chronology |
| [WMO SWIC](https://severeweather.wmo.int/) | CAP source directory | National severe-weather warnings |
| [ReliefWeb API](https://apidoc.reliefweb.int/) | Public API | Humanitarian reports, disasters and response |

## 6. Public warnings, air alerts and civil protection

There is no single universal public API for every country's sirens or military air-raid alarms. Weather warnings must never be relabelled as air-raid alerts.

| Source | Access | Scope / limitation |
|---|---|---|
| [WMO SWIC / GMAS CAP sources](https://severeweather.wmo.int/sources.html) | Public RSS/Atom directory | Directory lists CAP feeds for 151 issuing organisations; not proof of complete country/hazard coverage. |
| [MeteoAlarm / MeteoGate](https://api.meteogate.eu/warnings/) | Public OGC API EDR; direct APIs for approved high-reach users | European warnings from 33 EUMETNET members; portal lists CC BY 4.0. |
| [Meteoblue Warnings API](https://business.meteoblue.com/products/weather-apis/weather-warnings-api) | Commercial API | CAP 1.2 warnings from 80+ official national/regional authorities; provider advertises 15-minute feed updates. |
| National CAP feeds | Public country feeds | Civil protection and weather alerts; register authority-by-authority. |
| National emergency agencies | API, CAP, RSS, bulletins | Flood, fire, evacuation and shelter alerts; formats vary. |
| [Ukraine Air Alert](https://alerts.in.ua/) | Third-party API / terms | Ukraine-specific air-raid status; verify latency, history, terms and redistribution, and cross-check official authorities. |
| National air-raid / civil-defence authorities | Country-specific | Separate siren/air-raid sources where published; no universal standard or complete global feed found. |

Keep types separate: weather_warning, flood_warning, wildfire_warning, tsunami_warning, civil_emergency, evacuation_order, air_raid_alert, missile_attack_warning and shelter_order. Preserve original authority, language/text, CAP ID, issue/effective/onset/expiry, geometry, severity/urgency/certainty, status and message type. Never infer an air-raid alert from military activity.

## 7. Aviation, maritime and infrastructure

- Aviation notices: [FAA NOTAM](https://www.faa.gov/air_traffic/flight_info/aeronav/notams), [EUROCONTROL EAD](https://www.eurocontrol.int/service/european-ais-database). Coverage, registration and redistribution differ; NOTAMs are not a complete global picture.
- Flight context: [OpenSky Network API](https://opensky-network.org/apidoc/) and national authorities. Coverage is incomplete; absence of signal is not proof of absence. Keep display aggregated/delayed.
- Maritime: [Global Fishing Watch APIs](https://globalfishingwatch.org/our-apis/), [MarineTraffic](https://www.marinetraffic.com/) and port authorities. AIS coverage/licensing vary; use aggregate traffic and corridors, not tactical targeting.
- Ports/logistics: [UN/LOCODE](https://unece.org/trade/cefact/unlocode-code-list-country-and-territory), port authority notices.
- Roads/rail: national transport agencies, [OpenStreetMap](https://www.openstreetmap.org/copyright), [GTFS](https://gtfs.org/).

## 8. Integration and acceptance rules

1. Provider registry: provider, dataset, endpoint, auth mode, terms URL, attribution, licence, coverage, cadence, expected latency, quotas and operational status.
2. Provider-specific adapters behind common interfaces; preserve original payload and schema version.
3. Canonical types: events, warnings, observations, raster scenes, tiles, measurements and geometries. Do not merge provider observations into one untraceable value.
4. Store observed_at, issued_at, valid_from/to, published_at, retrieved_at, processed_at and provider_updated_at where available.
5. Validate geometry/CRS, timestamps, units, source identity and duplicate IDs; retain uncertainty.
6. Store licence review date and allowed operations: view, cache, derive, redistribute, commercial use, archive and export.
7. Rate-limit, cache, backoff, circuit-break, monitor freshness and expose stale/unavailable states. Never expose provider secrets in browser code.
8. Paid orders, tasking, subscriptions and billable operations require explicit user confirmation.
9. Show coverage gaps; distinguish “no warning found” from “no warning exists”.

## 9. Delivery order

- P0: CesiumJS globe, basemap, terrain abstraction, layer catalogue and timeline shell.
- P1: USGS earthquakes, GDACS, NASA EONET, FIRMS and NWS/MeteoAlarm.
- P2: WMO CAP directory, then country-specific civil-protection and air-raid feeds.
- P3: Open-Meteo plus NOAA/ECMWF/DWD; paid weather providers only after terms review.
- P4: Copernicus STAC/Sentinel Hub, NASA CMR/GIBS, Landsat; then Planet/Airbus/Vantor archive and tasking workflow.
- P5: Soil/geology/water/land cover via ISRIC WMS/WCS, HydroSHEDS, GLiM, FAO and Copernicus.
- P6: aviation notices, aggregate flight context, maritime/ports/logistics with licensing and safety controls.

## 10. Known gaps

SoilGrids REST is paused but WMS/WCS/WebDAV remain documented. WMO CAP is broad but not complete for all alert types. No universal global air-raid/siren API was identified. Planet, Airbus and Vantor ordering requires commercial access and explicit approval. This is a vetted starting catalogue, not an exhaustive list of every national dataset or commercial provider.


## 11. Air quality, atmosphere and climate

| Provider | Access | Layers | Caveats |
|---|---|---|---|
| [OpenAQ API v3](https://docs.openaq.org/about/about) | Public REST API | Ground PM2.5/PM10, SO2, NO2, CO, O3, black carbon and other station measurements | Does not represent every monitor in every country; store station/source coverage and measurement time. API v1/v2 are retired. |
| [Copernicus Atmosphere Monitoring Service (CAMS)](https://atmosphere.copernicus.eu/) | Atmosphere Data Store API | Global/regional air-quality forecasts and analyses, aerosols, greenhouse gases and atmospheric composition | Open/free products under product licence; API access and data delay vary by product. |
| [NOAA Air Resources Laboratory](https://www.ready.noaa.gov/) | Public models/products | Smoke, dispersion and atmospheric transport products | Model outputs are estimates, not direct observations. |
| [EUMETSAT](https://data.eumetsat.int/) | Data Store APIs | Atmospheric composition, aerosols, clouds and satellite observations | Product-specific access and latency. |

## 12. Ocean, coastal and cryosphere

| Provider | Access | Layers | Caveats |
|---|---|---|---|
| [Copernicus Marine Service](https://data.marine.copernicus.eu/products) | Copernicus Marine Toolbox / Python API / catalogue | Global and regional ocean temperature, salinity, currents, sea level, waves, sea ice, biogeochemistry and in-situ observations | Many products are open; resolution, update frequency and historical window vary. |
| [NOAA ERDDAP](https://opendap.co-ops.nos.noaa.gov/erddap/index.html) | REST/ERDDAP, OPeNDAP, CSV/NetCDF | Water levels, currents, sea temperature, winds, tides and coastal observations | Dataset-specific coverage and station density. |
| [NOAA PMEL ERDDAP](https://data.pmel.noaa.gov/pmel/erddap/index.html) | REST/ERDDAP | Oceanographic observations, drifters, Argo and research datasets | Catalogue is broad; each dataset has its own provenance and licence. |
| [NOAA CoastWatch](https://coastwatch.noaa.gov/) | ERDDAP, THREDDS, downloads | Sea-surface temperature, ocean colour, chlorophyll, salinity, sea-level and surface winds | Satellite and regional products have differing resolutions and latency. |
| [GEBCO](https://www.gebco.net/) | Global bathymetry grids | Ocean-floor elevation | Reference grid; not navigational charting. |

## 13. Population, settlements, land cover and human geography

| Provider | Access | Layers | Caveats |
|---|---|---|---|
| [Copernicus Global Human Settlement Layer (GHSL)](https://human-settlement.emergency.copernicus.eu/) | Open downloads / services | Population grids, built-up surface, settlement classes, urbanisation and exposure | Open/free products; retain epoch and methodology because datasets are not real-time. |
| [WorldPop](https://www.worldpop.org/) | Downloads / data hub | High-resolution population estimates and geospatial covariates | Estimates and input years vary; not a live census. |
| [ESA WorldCover](https://worldcover2021.esa.int/) | Open raster products | Global land cover classification | Product epoch and classification legend must be visible. |
| [Copernicus Land Monitoring Service](https://land.copernicus.eu/) | APIs / downloads | Land cover, vegetation, imperviousness, forest and land change | Product-specific resolution, licence and update cycle. |
| [Global Human Settlement Layer](https://human-settlement.emergency.copernicus.eu/) | Open products | Population, built-up areas, urban/rural classes | Avoid treating modelled population surfaces as exact counts. |

## 14. Cross-domain rule

The globe is a visualization and exploration surface, not the canonical data store. Raster tiles, point observations, polygons, forecast grids, alerts, and satellite scenes must retain their native temporal semantics, units, coordinate reference system, provider attribution, and uncertainty. A layer should be disabled or visibly marked stale when its source is unavailable or its licence is not cleared.


## 15. Global multi-hazard event APIs — implementation status

| Provider | API | Coverage | Integration decision |
|---|---|---|---|
| [NASA EONET v3](https://eonet.gsfc.nasa.gov/docs/v3) | https://eonet.gsfc.nasa.gov/api/v3/events/geojson?status=open | Curated open natural events: wildfires, severe storms, volcanoes, floods, drought, dust/haze, sea/lake ice; GeoJSON Point/Polygon and source links | GeoJSON adapter now normalizes EONET links, dates, categories, sources and polygon geometry. Registered as a disabled candidate pending explicit licence/retention review. |
| [GDACS](https://www.gdacs.org/gdacsapi/swagger/index.html) | GeoJSON API, RSS/GeoRSS, KML | Earthquakes, tropical cyclones, floods and other global disaster alerts | Keep disabled candidate until terms/disclaimer and redistribution conditions are approved. Attribution must identify GDACS; alerts are automated assessments, not verified ground truth. |
| [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/api/) | Area API, CSV/JSON; MAP_KEY required | Satellite-detected thermal anomalies and active-fire hotspots | Candidate for backend ingestion after key management, quota and attribution review. A hotspot is not proof of a wildfire. |

### EONET data semantics

- EONET v3 is the supported API version; v2.1 is deprecated.
- Event geometry is paired with dates; an event can have multiple geometries and may be represented by Point or Polygon.
- The closed field indicates the event lifecycle status, but the provider notes that it may not precisely represent the absolute end.
- Keep EONET category/source references and original event URL with each ingested record; do not convert curated metadata into an independently verified incident.
- Current CI fixture is synthetic. It validates parsing and persistence shape, not live NASA connectivity or real-world event accuracy.


## 9. Industrial facilities, mineral resources and economic zones

These are candidate/live map sources, not a claim of complete global coverage. Preserve source date, location precision, status and licence per feature.

| Layer | Provider / dataset | Access | Coverage and limitations |
|---|---|---|---|
| Industrial facilities | [OpenStreetMap](https://www.openstreetmap.org/) via [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) | Viewport-bounded Overpass QL query | Industrial/factory, works, petroleum wells and power plants. Global community map; completeness varies by country. Ways/relations represented by centre coordinates. ODbL attribution and usage policy apply; cache and throttle. |
| Industrial facilities — curated | [Oxford GeoAsset](https://sustainablefinance.ox.ac.uk/research/spatial-finance/geoasset-databases/) | Download datasets | Cement (3,117), iron & steel (1,598), pulp & paper (3,403), petrochemicals (303 ethylene and 295 base chemical facilities in Europe/North America); sector-specific coverage, not all factories. |
| Industrial and energy assets | [Global Energy Monitor](https://globalenergymonitor.org/) / [GEM Ownership API](https://api.globalenergymonitor.org/openapi.json) | Tracker downloads and paginated API | Power, coal, oil/gas, iron/steel, cement, chemicals, mines and pipelines. Explicit capacity thresholds, status definitions and exact/approximate location distinctions. Do not download the entire catalogue into the browser. |
| Critical mineral resources | [USGS Global Distribution of Selected Mines, Deposits, and Districts](https://www.usgs.gov/data/global-distribution-selected-mines-deposits-and-districts-critical-minerals) | [ArcGIS FeatureServer point layer](https://energy.usgs.gov/arcgis/rest/services/Hosted/Global_distribution_of_selected_critical_minerals/FeatureServer/2) | Selected mines, deposits, districts and regions for 22 mineral groups; mostly 2017-era source data and some approximate locations. Public domain / CC0 data release. |
| Special economic zones | [World Bank Global Special Economic Zones](https://datacatalog.worldbank.org/search/dataset/0037742/special-economic-zones-sez) | [ArcGIS FeatureServer point layer](https://services.arcgis.com/iQ1dY19aHwbSDYIF/ArcGIS/rest/services/Special_Economic_Zones_(SEZ)/FeatureServer/0) | 586 researched zones in the 2021 dataset, a subset of estimated 3,500–4,000 global zones. CC BY 4.0. Point geometry only; not legal boundaries. |

### Globe implementation notes — 30 December 2026

- Added independent Cesium toggles for industrial facilities, critical mineral resources and special economic zones.
- Industrial facilities are fetched from Overpass for the current regional viewport (maximum 18 degrees); two public instances are tried sequentially. Ways/relations are shown at centre points.
- USGS mineral points and World Bank SEZ points are loaded only when enabled.
- Frontend requests are a prototype. Production should use Satori ingestion, caching, PostGIS viewport queries and provider-specific freshness/licence metadata. Browser/CORS and performance validation remain required.

## 10. Government institutions and Wikimapia-like place discovery

| Layer | Provider | Access | Coverage / caveats |
|---|---|---|---|
| Government institutions | [OpenStreetMap](https://www.openstreetmap.org/) via [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) | Viewport-bounded queries for `office=government`, `government=*`, `building=government`, `amenity=townhall/courthouse/police/fire_station`, `diplomatic=embassy/consulate` | Global community mapping; coverage and tagging vary by country. A mapped building or office is not proof that the institution is currently operating. |
| Public places and landmarks | [OpenStreetMap](https://www.openstreetmap.org/) via Overpass | Viewport-bounded queries for tourism attractions, historic sites, museums, parks, libraries, theatres, public venues, natural landmarks, airports and railway stations | Named POIs and source object links; not exhaustive. Preserve OSM object ID and attribution. |
| Entity enrichment | [Wikidata Query Service](https://query.wikidata.org/) | SPARQL endpoint, preferably queried from a cached backend | Multilingual labels, official websites, coordinates and linked identifiers where contributed. Coverage is uneven; not a substitute for official registers. |
| Community place polygons and descriptions | [Wikimapia API](https://wikimapia.org/api) | Place.Getbyarea (bbox), Place.Getbyid, Place.Search; JSON/KML and geometry options; API key required | API docs describe contributor-created polygons/rectangles, place titles, categories, descriptions, photos and location. The same documentation says free access is for non-commercial use with source attribution. Review current terms and Satory's commercial status before enabling; keep key server-side. |

### Implementation notes — 30 December 2026

- Added independent Cesium layers for government institutions and places/landmarks.
- Both query the current region using Overpass; government layer includes national/local government offices, government bodies, town halls, courts, police/fire and diplomatic missions (maximum 8° viewport).
- Places layer includes tourism, historic, civic/cultural, park, selected natural, airport and railway POIs (maximum 3° viewport to keep response sizes bounded).
- The current converter uses representative centre points for ways/relations. It exposes source object IDs/URLs and available descriptive metadata in feature properties.
- Wikidata and Wikimapia are catalogued as follow-on enrichment/integration sources; neither is called from the browser. Wikimapia integration is blocked on API key and licence review.
- Production follow-up: cache through backend ingestion, preserve tags/source timestamps/licences, add polygon geometry and entity deduplication, and enrich verified official names/URLs from national registers and Wikidata.

## 11. Global telephone directories and public contact points

| Source | Data | Access / integration | Scope and caveats |
|---|---|---|---|
| [OpenStreetMap](https://www.openstreetmap.org/) `phone`, `contact:phone` | Public POI phone numbers, business/institution names, categories, coordinates and addresses | Overpass API for bounded map queries; regional extracts/replication for production | Community contributed, uneven by country. OSM guidance recommends international phone format and says contact data should be attached to POIs, not private addresses. ODbL attribution and database-reuse terms apply. |
| [Wikidata P1329](https://www.wikidata.org/wiki/Property:P1329) | Phone number statements on organizations, facilities, places and other entities | WDQS for bounded lookups; dumps for bulk processing; join by Wikidata QID/coordinates | Around 305k statements were shown in property statistics at research time; not a comprehensive directory. Property guidance asks for RFC3966-like international format and references. It can contain personal numbers; filter to organizations/facilities and require source references. |
| National/local official directories | Ministries, municipalities, courts, public agencies, emergency services, public hospitals, schools/universities, public utilities | Country-by-country adapters for official APIs, open-data portals, bulk files or public web directories | No universal global API. Record licence, attribution, country, last updated, source URL, source record ID, category and whether a number is an organization switchboard or direct public contact. |
| Public business registers and chambers | Public company switchboards and business contact numbers | Official open registers where published; optional chamber datasets with explicit reuse terms | Company registers do not always publish telephone numbers. Exclude private/residential subscriber data and personal mobile numbers. |
| Commercial business-contact aggregators | Cross-border company phone records | Optional only if licence explicitly permits non-commercial reuse and redistribution | Not included in the free baseline. Validate provenance, privacy rights, coverage and export/redistribution terms before ingestion. |

### Telephone data rules

- Preserve original phone string, country context, extension and source. Normalize to E.164 only when country/region context makes it unambiguous; never invent a country code.
- Keep organization switchboards, public service lines and business contact numbers distinct from personal/mobile numbers.
- Do not ingest private residential subscriber directories or bulk personal phone lists, even if discoverable online. Non-commercial project status does not remove privacy obligations.
- Deduplicate by normalized number + entity + source, not phone number alone (switchboards can be shared).
- Keep provenance and licence per record; support corrections/takedown and source-specific retention.
- Do not scrape Google Maps, Yelp or other services unless their terms and licences explicitly allow this data reuse.


### Individual personal phone numbers — conditional, source-gated

Personal numbers are not categorically excluded from the architecture. They may be ingested only when the record is explicitly published for this type of reuse with a documented lawful basis (for example, informed opt-in consent covering Satori's directory and stated purpose, or a specific statutory/public-register disclosure rule permitting the reuse). Public accessibility alone is insufficient.

| Source class | Candidate data | Admission rule |
|---|---|---|
| Opt-in personal/professional directory | A person's submitted public work or contact number | Verify identity/control of number, explicit documented consent, exact purpose, display scope, retention period and withdrawal route. Default to professional context; do not infer home location. |
| Statutory public registers | Licensed professionals, elected/appointed public roles, sole traders where the register lawfully publishes contact details | Record exact statute/register terms, fields legally open, reuse permissions, jurisdiction and source update policy; do not assume every field is reusable. |
| Official public records with mandated disclosure | Public contact details of named officials or representatives | Include only fields whose publication and downstream reuse are legally permitted; distinguish official duty numbers from personal numbers. |
| General web/social pages | Numbers visible in profiles, posts, PDFs or cached pages | Not admitted solely because they are publicly viewable. Require an explicit reuse grant or documented lawful basis and compatible source terms. |
| Leaks, breach data, private subscriber lists, scraped messaging/contact books | Private/personal numbers | Excluded. No import, enrichment, matching or redistribution. |

Every personal-number record must carry: data-subject type; source URL and record ID; jurisdiction; collection time; source licence/terms; lawful-basis code; consent evidence reference or exact legal provision; purpose; allowed display/reuse scope; retention/review date; notice status; correction/objection/withdrawal status. Keep access controls and audit logs. Do not store the full consent document in a public record; keep a restricted evidence reference. Build removal and anti-reimport handling before the first personal-number source is enabled.

Ukraine-specific note: the Law on Personal Data Protection treats collection/processing and dissemination as regulated operations; dissemination generally requires the subject's consent unless a statutory exception applies. Ukraine's Open Data Law permits reuse of open data containing personal data only under specified conditions, including anonymisation, consent, publication required by law, or where restriction is prohibited by law. Verify the current official consolidated law and source-specific terms for each feed. GDPR/other national regimes may also apply. Non-commercial status alone is not sufficient.

Official/legal references: [Ukraine Law 2297-VI, Personal Data Protection](https://zakon.rada.gov.ua/laws/show/2297-17#Text); [Ukraine Law 2939-VI, Access to Public Information](https://zakon.rada.gov.ua/laws/show/2939-17#Text); [GDPR Articles 5–6](https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng/); [OSM privacy guidance](https://wiki.openstreetmap.org/wiki/Mapping_private_information); [OSMF Terms of Use](https://osmfoundation.org/wiki/Terms_of_Use).


### IMF SDMX 3.0 endpoint and CI fixture — 30 December 2026

- Correct version selector: `+` for the latest dataflow version, yielding `/data/dataflow/{agency}/{dataflow}/+/{key}`. A current, reproducible IMF SDMX 3.0 client constructs the observation path with `version="+"`; the earlier `~` change was incorrect and has been reverted.
- Replaced the retired legacy `IFS` CI fixture with the current `IMF.STA/CPI` dataflow and documented sample key `USA.CPI._T.IX.M`. Its dimensions are `COUNTRY`, `INDEX_TYPE`, `COICOP_1999`, `TYPE_OF_TRANSFORMATION`, and `FREQUENCY`; the CI config maps country and indicator dimensions explicitly.
- IMF API documentation confirms SDMX 2.1/3.0 access. The current example client documents the CPI key and raw data request. These references establish request construction, not a live IMF payload received by Satori.
- References: [IMF API](https://data.imf.org/en/Resource-Pages/IMF-API); [IMF CPI data example and dimensions](https://github.com/pedrobtz/imf.data/blob/main/vignettes/getting-started.Rmd); [client request construction](https://github.com/pedrobtz/imf.data/blob/main/R/sdmx_api.R).
- A bounded live request to the official IMF endpoint and normalization of its actual response remain required before production activation.
