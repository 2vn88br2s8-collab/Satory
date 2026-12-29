# Global webcam and street-level imagery sources

**Status:** provider adapter and authenticated viewport API implemented; live connectivity not verified.  
**Last reviewed:** 2026-12-29.  
**Coverage statement:** no known open API provides a live camera on every street in every country. Coverage is sparse and uneven; display measured coverage and source gaps, never imply completeness.

## Source classes

1. **Live/public webcams:** public streams or periodically refreshed still images published by camera operators or licensed aggregators.
2. **Traffic cameras:** road authority and municipality cameras, exposed through official open-data portals or explicit public embeds.
3. **Weather and tourism cameras:** mountain, coast, harbor, resort, city-square and airport cameras.
4. **Street-level imagery archives:** geotagged photographs and sequences captured in the past. These are not live feeds and must be labelled with capture dates.
5. **Commercial camera networks:** only through documented API and a valid licence/contract.

## Initial providers

| Provider | Data / API | Access and limits | Satory status |
|---|---|---|---|
| [Windy Webcams API v3](https://api.windy.com/webcams/docs) | Worldwide webcam directory; viewport map clusters, camera details, location, categories, preview images and timelapse/player links | API key in `x-windy-api-key` header. Free tier allows linking/embedding with limited image size and listing offset (maximum 1,000); professional tier lists all cameras and has higher limits. Free image tokens expire quickly (API docs state 10 minutes; pricing page states 15 minutes), so refresh from API on each page/view load. | Backend adapter and authenticated viewport endpoint implemented; disabled until a key is configured |
| [KartaView API](https://kartaview.org/doc/) | Crowdsourced street-level photos and geotagged sequences, capture timestamps, coverage tiles | Public read endpoints generally do not require authentication; token required for uploads, profiles and higher limits. Historical imagery, not a live camera feed. | Candidate for a separate historical-imagery layer |
| [Municipal / road authority open data](https://opendata.city/) | Traffic cameras, intersections, roads, public squares, transit hubs | No universal endpoint; each city publishes its own API/catalogue, format, refresh schedule and licence. Integrate only official, public, reviewed feeds. | Country/city registry to be built |
| [SkylineWebcams](https://www.skylinewebcams.com/) and [EarthCam](https://www.earthcam.com/) | Commercial/public webcam networks and embeds | Do not scrape pages or streams. API, embedding, caching and redistribution rights require provider-specific confirmation. | Vendor review only; no integration or subscription approved |

## Windy adapter

The Satory backend uses the documented V3 map-clusters endpoint:
`GET https://api.windy.com/webcams/api/v3/map/clusters`

- Query the current globe viewport (north/south latitude, east/west longitude, zoom); do not download the entire directory on every pan.
- Request only categories, images, location, player and URLs required by the globe.
- Send the API key only as `x-windy-api-key` from the backend. Never put it in browser code, query strings, logs or source-control history.
- API requests are pinned to validated public DNS addresses; redirects are rejected; response size and WGS84 coordinates are bounded and validated.
- Return only normalized camera metadata and approved HTTPS Windy links. No image bytes are stored by default.
- Image URLs are temporary tokenized URLs. Do not persist or cache them as durable links; refresh on page load/viewport refresh and use `Cache-Control: no-store`.
- When a preview is displayed, link the image to the Windy webcam page and show the required credit: **“Webcams provided by Windy.com”**. Use images only at the API-provided size or smaller.
- Free tier is the initial target. The Professional plan is a paid annual subscription; no upgrade or payment is authorized. Current pricing must be rechecked before any purchase.

## Coverage and safety rules

- A street with no camera marker means “no camera in the connected datasets”, not “no camera exists”.
- Distinguish live video, refreshed still, timelapse, and historical street-level photo. Show last update/capture time and provider status.
- Prefer operator-published public feeds. Do not discover or access private IP cameras, guessed RTSP endpoints, password-protected devices, or cameras that require bypassing access controls.
- Do not perform facial recognition, identify private individuals, track a person or vehicle across cameras, or infer identity from camera footage.
- Do not bulk-store or redistribute image/video archives unless the provider licence explicitly permits it. Default to transient display and minimal metadata.
- Do not expose exact camera details for restricted or sensitive facilities merely because an endpoint is technically reachable; follow the operator's access and publication scope.
- Keep provider attribution, source URL, licence, capture time, last checked time, geography and operational status with every camera record.
- Camera availability and public visibility can change at any time. A directory listing or “active” status is not proof that a live stream is currently working.

## Planned rollout

1. Configure a Windy API key in the backend environment and verify the free-tier account against a small viewport.
2. Render viewport-scoped camera markers on the Cesium globe; open a Windy-linked preview/player on selection.
3. Add country/city registry for official traffic-camera APIs and open-data catalogues.
4. Add KartaView as a separate historical street-imagery layer, visibly labelled with capture dates.
5. Measure coverage by country, city and road segment; publish coverage gaps and provider freshness.
6. Review additional commercial networks only after API/licence terms are confirmed and any costs are explicitly approved.
