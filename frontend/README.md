# Satory 3D Globe

Initial CesiumJS frontend for Satory.

## Run locally

```bash
cd frontend
npm install
npm run dev
```

Open the Vite URL shown in the terminal (normally http://localhost:5173).

## Implemented

- Interactive CesiumJS WGS84 globe, OpenStreetMap imagery and optional Cesium World Terrain.
- USGS all-hour earthquakes and NWS active weather warnings.
- Industrial facilities from OpenStreetMap Overpass, queried by current globe viewport.
- Global critical-mineral deposits, mines and districts from the USGS ArcGIS feature service.
- World Bank special economic zone point layer (586 records in the published 2021 dataset).

## Data quality and coverage

- OpenStreetMap industrial tagging is uneven by country. The industrial layer loads only at regional zoom (viewport no wider/taller than 18 degrees); ways/relations are represented by their centre point.
- The USGS critical-minerals dataset covers selected mines, deposits, districts and regions for 22 mineral groups, using mostly 2017-era source information. Locations can be approximate; it is not a complete current inventory.
- The World Bank SEZ dataset is a 2021 point inventory of 586 researched zones. The World Bank catalog describes it as a subset of an estimated 3,500–4,000 global zones; markers are representative points, not legal boundaries.
- Public providers may be rate-limited, delayed or unavailable. Production should move requests behind cached Satory ingestion/API and preserve source, version, licence, observation date, location precision and geometry provenance.

## Limitations

- This is a frontend prototype, not a deployed service; the authenticated Satory backend is not yet connected.
- NWS is US-only and reports weather warnings, not air-raid alerts.
- Cesium World Terrain depends on Cesium ion access and quotas; the globe remains usable without it.
- OpenStreetMap tile usage policy and attribution apply.
- Never put provider secrets in frontend code. Paid archive orders and tasking require backend handling and explicit user confirmation.
