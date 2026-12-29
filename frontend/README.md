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

- Interactive CesiumJS WGS84 globe.
- OpenStreetMap imagery with attribution.
- Optional Cesium World Terrain loading, with ellipsoid fallback.
- USGS all-hour earthquake GeoJSON layer.
- NWS active weather warnings GeoJSON layer.
- Optional Windy public webcam markers for the current globe viewport; selecting a marker shows a preview linked to Windy with required attribution.
- Layer catalogue placeholders for soil, geology, satellite imagery, disasters, civil alerts, aviation and maritime data.

## Limitations

- This is a frontend prototype, not a deployed service.
- Webcam layer requires the authenticated Satory backend and `SATORY_WINDY_WEBCAMS_API_KEY`; without them it remains unavailable.
- Windy camera coverage is incomplete and uneven; no provider supplies a live camera for every street. The free API tier has image-size and listing limits; image URLs are temporary and refreshed per viewport.
- NWS is US-only and reports weather warnings, not air-raid alerts.
- Windy previews are refreshed still images/player links, not necessarily a continuous live video stream. Historical street-level imagery will be a separate layer.
- Cesium World Terrain depends on Cesium ion access and quotas; the globe remains usable without it.
- OpenStreetMap tile usage policy and attribution apply.
- Public feeds may be rate-limited, delayed or unavailable. Production ingestion belongs behind Satory adapters and the durable queue.
- Never put provider secrets in frontend code. Paid archive orders and tasking require backend handling and explicit user confirmation.
