import {
  Cartesian3, Color, GeoJsonDataSource, ImageryLayer,
  OpenStreetMapImageryProvider, Viewer, createWorldTerrainAsync,
} from "cesium";
import "cesium/Build/Cesium/Widgets/widgets.css";
import "./style.css";
import { selectPublicPhoneDirectoryElements } from "./phone-directory";
import { OverpassResponseCache } from "./overpass-cache";
import { beginSignIn, completeSignIn, getAccessToken, isOidcConfigured, signOut } from "./oidc";
import { createSatoryMapRequest, type SatoryOsmLayer } from "./satory-map";

type LayerId = "earthquakes" | "weather-alerts" | "industrial-sites" | "mineral-resources" | "economic-zones" | "government-institutions" | "places-and-landmarks" | "telephone-directory";
const active: Record<LayerId, boolean> = {
  earthquakes: false, "weather-alerts": false, "industrial-sites": false,
  "mineral-resources": false, "economic-zones": false,
  "government-institutions": false, "places-and-landmarks": false,
  "telephone-directory": false,
};
const sources = new Map<LayerId, GeoJsonDataSource>();
const app = document.querySelector<HTMLDivElement>("#app");
if (!app) throw new Error("Application root is missing");

app.innerHTML =
  '<main class="shell"><header class="topbar"><div class="brand"><span class="brand-mark">S</span><div><strong>SATORY</strong><small>GLOBAL INTELLIGENCE</small></div></div><div class="top-status"><span class="live-dot"></span> DATA PLATFORM <span class="status-muted">/ GLOBE PREVIEW</span></div><button class="auth-button" id="sign-in" type="button">Войти</button><button class="icon-button" id="home-view" aria-label="Вернуться к глобусу">◎</button></header>' +
  '<section class="workspace"><aside class="sidebar"><div class="eyebrow">GLOBAL MONITORING</div><h1>Слои планеты</h1><p class="intro">Независимые тематические слои. Источник, дата и точность данных сохраняются отдельно.</p>' +
  '<div class="section-title">ПРИРОДНЫЕ ЯВЛЕНИЯ</div>' +
  '<label class="layer-row"><span class="layer-icon quake">⌁</span><span><b>Землетрясения</b><small>USGS · GeoJSON · Global</small></span><input type="checkbox" data-layer="earthquakes"></label>' +
  '<label class="layer-row"><span class="layer-icon weather">☁</span><span><b>Погодные предупреждения</b><small>NWS · США · GeoJSON</small></span><input type="checkbox" data-layer="weather-alerts"></label>' +
  '<div class="section-title">ПРОМЫШЛЕННОСТЬ</div><label class="layer-row"><span class="layer-icon industry">▦</span><span><b>Заводы и предприятия</b><small>OpenStreetMap · по области обзора</small></span><input type="checkbox" data-layer="industrial-sites"></label>' +
  '<div class="section-title">ПРИРОДНЫЕ РЕСУРСЫ</div><label class="layer-row"><span class="layer-icon minerals">◆</span><span><b>Месторождения и минералы</b><small>USGS · 22 группы минералов</small></span><input type="checkbox" data-layer="mineral-resources"></label>' +
  '<div class="section-title">ЭКОНОМИЧЕСКАЯ ГЕОГРАФИЯ</div><label class="layer-row"><span class="layer-icon zones">◇</span><span><b>Свободные экономические зоны</b><small>World Bank · 586 точек · 2021</small></span><input type="checkbox" data-layer="economic-zones"></label>' +
  '<div class="section-title">ГОСУДАРСТВО</div><label class="layer-row"><span class="layer-icon government">▣</span><span><b>Государственные учреждения</b><small>OSM · органы власти и публичные службы</small></span><input type="checkbox" data-layer="government-institutions"></label><div class="section-title">КАРТА МЕСТ И ОБЪЕКТОВ</div><label class="layer-row"><span class="layer-icon places">⌖</span><span><b>Места и достопримечательности</b><small>OSM · исторические, культурные и городские POI</small></span><input type="checkbox" data-layer="places-and-landmarks"></label><div class="section-title">КОНТАКТЫ И СПРАВОЧНИКИ</div><label class="layer-row"><span class="layer-icon phones">☎</span><span><b>Телефонные справочники мира</b><small>OSM · публичные телефоны организаций</small></span><input type="checkbox" data-layer="telephone-directory"></label><div class="layer-status" id="layer-status" role="status" aria-live="polite">Слои загружаются только по запросу.</div>' +
  '<div class="section-title">СКОРО В КАТАЛОГЕ</div><div class="catalog-row"><span class="catalog-dot"></span><span>Почвы и геология<small>ISRIC · FAO · OneGeology</small></span><em>ПЛАН</em></div><div class="catalog-row"><span class="catalog-dot"></span><span>Спутниковые снимки<small>Copernicus · NASA · Landsat</small></span><em>ПЛАН</em></div><div class="catalog-row"><span class="catalog-dot"></span><span>Пожары и катастрофы<small>NASA FIRMS · GDACS · EONET</small></span><em>ПЛАН</em></div><div class="catalog-row"><span class="catalog-dot"></span><span>Гражданские тревоги<small>WMO CAP · национальные API</small></span><em>ПЛАН</em></div><div class="catalog-row"><span class="catalog-dot"></span><span>Авиация и море<small>NOTAM · AIS · порты</small></span><em>ПЛАН</em></div>' +
  '<div class="sidebar-foot"><b>ПРОИСХОЖДЕНИЕ ДАННЫХ</b><p>У объектов отображаются доступные сведения о поставщике, статусе и местоположении. Покрытие и точность различаются по странам.</p></div></aside>' +
  '<section class="globe-panel"><div id="globe" aria-label="Интерактивный трёхмерный глобус Земли"></div><div class="globe-label"><span class="live-dot"></span> EARTH / 3D</div><div class="coordinates" id="coordinates">WGS84 · GLOBAL VIEW</div><div class="timeline"><span>ИСТОРИЯ</span><input type="range" min="0" max="100" value="100" disabled /><span>СЕЙЧАС</span></div><div class="attribution">© OpenStreetMap contributors · USGS · World Bank</div></section></section></main>';

const globeElement = document.querySelector<HTMLDivElement>("#globe");
if (!globeElement) throw new Error("Globe container is missing");
const viewer = new Viewer(globeElement, {
  animation: false, baseLayerPicker: false, fullscreenButton: false,
  geocoder: false, homeButton: false, infoBox: true, navigationHelpButton: false,
  sceneModePicker: false, selectionIndicator: true, timeline: false, vrButton: false,
  baseLayer: false, contextOptions: { webgl: { alpha: false, antialias: true } },
});
viewer.imageryLayers.add(new ImageryLayer(new OpenStreetMapImageryProvider({
  url: "https://tile.openstreetmap.org/", credit: "© OpenStreetMap contributors",
})));
viewer.scene.globe.baseColor = Color.fromCssColorString("#17283a");
viewer.scene.backgroundColor = Color.fromCssColorString("#030812");
viewer.camera.setView({ destination: Cartesian3.fromDegrees(18, 28, 22_000_000) });
void createWorldTerrainAsync({ requestWaterMask: true, requestVertexNormals: true })
  .then((terrain) => { if (!viewer.isDestroyed()) viewer.terrainProvider = terrain; })
  .catch(() => {
    const label = document.querySelector<HTMLDivElement>(".coordinates");
    if (label) label.textContent = "WGS84 · ELLIPSOID TERRAIN FALLBACK";
  });

const urls: Partial<Record<LayerId, string>> = {
  earthquakes: "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
  "weather-alerts": "https://api.weather.gov/alerts/active?status=actual",
  "mineral-resources": "https://energy.usgs.gov/arcgis/rest/services/Hosted/Global_distribution_of_selected_critical_minerals/FeatureServer/2/query",
  "economic-zones": "https://services.arcgis.com/iQ1dY19aHwbSDYIF/ArcGIS/rest/services/Special_Economic_Zones_(SEZ)/FeatureServer/0/query",
};
const styles: Record<LayerId, { color: Color; size: number }> = {
  earthquakes: { color: Color.ORANGE, size: 9 },
  "weather-alerts": { color: Color.CYAN, size: 9 },
  "industrial-sites": { color: Color.fromCssColorString("#f0a44b"), size: 8 },
  "mineral-resources": { color: Color.fromCssColorString("#b59af7"), size: 9 },
  "economic-zones": { color: Color.fromCssColorString("#45c8d8"), size: 10 },
  "government-institutions": { color: Color.fromCssColorString("#70a8ff"), size: 10 },
  "places-and-landmarks": { color: Color.fromCssColorString("#67d6a3"), size: 7 },
  "telephone-directory": { color: Color.fromCssColorString("#f0c35a"), size: 10 },
};
const MAX_MAP_RESPONSE_BYTES = 8 * 1024 * 1024;
const API_BASE_URL = (import.meta.env.VITE_SATORY_API_BASE_URL ?? "").replace(/\/+$/, "");

async function readBoundedJson<T>(response: Response): Promise<T> {
  const declaredLength = Number(response.headers.get("content-length") ?? 0);
  if (Number.isFinite(declaredLength) && declaredLength > MAX_MAP_RESPONSE_BYTES) {
    throw new Error("Map API response exceeds the 8 MiB limit.");
  }
  if (!response.body) throw new Error("Map API returned an empty response.");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_MAP_RESPONSE_BYTES) {
        await reader.cancel("Response size limit exceeded");
        throw new Error("Map API response exceeds the 8 MiB limit.");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    return JSON.parse(new TextDecoder().decode(bytes)) as T;
  } catch {
    throw new Error("Map API returned invalid JSON.");
  }
}

type OverpassPayload = {
  elements: unknown[];
  cache_hit?: boolean;
  candidate_count?: number;
  truncated?: boolean;
};
const overpassResponseCache = new OverpassResponseCache<OverpassPayload>({
  ttlMs: 5 * 60 * 1000,
  maxEntries: 8,
  maxBytes: 16 * 1024 * 1024,
});

async function fetchSatoryOsm(
  layer: SatoryOsmLayer,
  bbox: string,
  signal: AbortSignal,
): Promise<{ payload: OverpassPayload; cacheHit: boolean } | null> {
  const cacheKey = layer + ":" + bbox;
  const cached = overpassResponseCache.get(cacheKey);
  if (cached) return { payload: cached, cacheHit: true };

  const token = getAccessToken();
  if (!token) throw new Error("Для загрузки данных OpenStreetMap войдите в Satory.");
  const request = createSatoryMapRequest(
    API_BASE_URL, window.location.origin, layer, bbox, token, signal,
  );
  let response: Response;
  try {
    response = await fetch(request.url, request.init);
  } catch (error) {
    if (signal.aborted) return null;
    throw error;
  }
  if (response.status === 401) {
    signOut();
    void clearAuthenticatedMapData();
    const button = document.querySelector<HTMLButtonElement>("#sign-in");
    if (button) { button.textContent = "Войти"; button.title = "Сессия истекла — войдите снова"; }
    throw new Error("Сессия истекла или токен отклонён. Войдите снова.");
  }
  if (response.status === 403) {
    throw new Error("У этой учётной записи нет доступа к Satory.");
  }
  if (!response.ok) {
    throw new Error("Satory API: HTTP " + response.status);
  }
  const payload = await readBoundedJson<OverpassPayload>(response);
  if (!payload || !Array.isArray(payload.elements)) {
    throw new Error("Satory API вернул некорректный список объектов.");
  }
  const byteSize = new TextEncoder().encode(JSON.stringify(payload)).byteLength;
  overpassResponseCache.set(cacheKey, payload, byteSize);
  return { payload, cacheHit: false };
}

async function clearAuthenticatedMapData(): Promise<void> {
  overpassResponseCache.clear();
  industrialAbort?.abort();
  industrialRequestId += 1;
  lastBbox = "";
  for (const id of [
    "industrial-sites",
    "government-institutions",
    "places-and-landmarks",
    "telephone-directory",
  ] as const) {
    thematicAbort.get(id)?.abort();
    thematicIds.set(id, (thematicIds.get(id) ?? 0) + 1);
    thematicBboxes.delete(id);
    active[id] = false;
    const control = document.querySelector<HTMLInputElement>(`[data-layer="${id}"]`);
    if (control) control.checked = false;
    const previous = sources.get(id);
    if (previous) {
      await viewer.dataSources.remove(previous, true);
      sources.delete(id);
    }
  }
}

function status(message: string, error = false): void {
  const node = document.querySelector<HTMLDivElement>("#layer-status");
  if (node) { node.textContent = message; node.dataset.state = error ? "error" : "info"; }
}
function arcGisUrl(base: string): string {
  const url = new URL(base);
  url.search = new URLSearchParams({
    where: "1=1", outFields: "*", returnGeometry: "true", outSR: "4326", f: "geojson",
  }).toString();
  return url.toString();
}
type OSMElement = {
  type?: string; id?: number; lat?: number; lon?: number;
  center?: { lat?: number; lon?: number }; tags?: Record<string, string>;
};
function overpassCollection(elements: unknown[]): object {
  const features: object[] = [];
  for (const raw of elements) {
    if (!raw || typeof raw !== "object") continue;
    const element = raw as OSMElement;
    const lat = element.lat ?? element.center?.lat;
    const lon = element.lon ?? element.center?.lon;
    if (typeof lat !== "number" || typeof lon !== "number" ||
        !Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) continue;
    const tags = element.tags ?? {};
    features.push({
      type: "Feature",
      id: String(element.type ?? "osm") + "/" + String(element.id ?? ""),
      geometry: { type: "Point", coordinates: [lon, lat] },
      properties: {
        name: tags.name ?? tags["name:en"] ?? "Unnamed facility",
        industrial: tags.industrial ?? "", man_made: tags.man_made ?? "",
        power: tags.power ?? "", product: tags.product ?? "", operator: tags.operator ?? "",
        government: tags.government ?? "", office: tags.office ?? "", amenity: tags.amenity ?? "",
        shop: tags.shop ?? "", healthcare: tags.healthcare ?? "", craft: tags.craft ?? "",
        public_transport: tags.public_transport ?? "",
        diplomatic: tags.diplomatic ?? "", tourism: tags.tourism ?? "", historic: tags.historic ?? "",
        leisure: tags.leisure ?? "", natural: tags.natural ?? "", aeroway: tags.aeroway ?? "",
        railway: tags.railway ?? "",
        description: tags.description ?? tags["description:en"] ?? "", website: tags.website ?? "",
        wikidata: tags.wikidata ?? "", wikipedia: tags.wikipedia ?? "",
        opening_hours: tags.opening_hours ?? "",
        addr_street: tags["addr:street"] ?? "", addr_housenumber: tags["addr:housenumber"] ?? "",
        addr_place: tags["addr:place"] ?? "", addr_city: tags["addr:city"] ?? "",
        addr_postcode: tags["addr:postcode"] ?? "", addr_country: tags["addr:country"] ?? "",
        address: tags["addr:full"] ?? [
          tags["addr:street"] && [tags["addr:street"], tags["addr:housenumber"]].filter(Boolean).join(" "),
          tags["addr:place"], tags["addr:city"], tags["addr:postcode"], tags["addr:country"],
        ].filter(Boolean).join(", "),
        phone: tags.phone ?? "", contact_phone: tags["contact:phone"] ?? "",
        fax: tags.fax ?? tags["contact:fax"] ?? "",
        source: "OpenStreetMap", osm_type: element.type ?? "", osm_id: element.id ?? "",
        osm_url: "https://www.openstreetmap.org/" + String(element.type ?? "node") + "/" + String(element.id ?? ""),
        location_precision: element.type === "node" ? "node coordinate" : "way/relation centre",
      },
    });
  }
  return { type: "FeatureCollection", features };
}
let industrialAbort: AbortController | null = null;
let industrialRequestId = 0;
let lastBbox = "";
async function refreshIndustrial(): Promise<void> {
  if (!active["industrial-sites"]) return;
  const rect = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid);
  if (!rect) { status("Не удалось определить область обзора.", true); return; }
  const west = rect.west * 180 / Math.PI;
  const south = rect.south * 180 / Math.PI;
  const east = rect.east * 180 / Math.PI;
  const north = rect.north * 180 / Math.PI;
  const width = east - west;
  const height = north - south;
  if (width <= 0 || width > 18 || height > 18) {
    industrialAbort?.abort();
    industrialRequestId += 1;
    lastBbox = "";
    const previous = sources.get("industrial-sites");
    if (previous) { await viewer.dataSources.remove(previous, true); sources.delete("industrial-sites"); }
    status("Для слоя предприятий приблизьте глобус до региона (область обзора до 18°).");
    return;
  }
  const bbox = [south, west, north, east].map(v => v.toFixed(2)).join(",");
  if (bbox === lastBbox && sources.has("industrial-sites")) return;
  industrialAbort?.abort();
  const controller = new AbortController();
  industrialAbort = controller;
  const requestId = ++industrialRequestId;
  status("Загружаем предприятия OpenStreetMap в текущей области…");
  const fetched = await fetchSatoryOsm("industrial-sites", bbox, controller.signal);
  if (!fetched) return;
  const { payload, cacheHit } = fetched;
  if (requestId !== industrialRequestId || !active["industrial-sites"]) return;
  const collection = overpassCollection(payload.elements.slice(0, 5000));
  const style = styles["industrial-sites"];
  const source = await GeoJsonDataSource.load(collection, {
    clampToGround: true, markerColor: style.color, markerSize: style.size,
    stroke: style.color, fill: style.color.withAlpha(0.18), strokeWidth: 2,
  });
  if (requestId !== industrialRequestId || !active["industrial-sites"]) return;
  const previous = sources.get("industrial-sites");
  if (previous) await viewer.dataSources.remove(previous, true);
  await viewer.dataSources.add(source);
  sources.set("industrial-sites", source);
  lastBbox = bbox;
  status("Предприятий в области: " + (collection as { features: unknown[] }).features.length +
    (payload.truncated ? " (показаны первые 5 000 из " + String(payload.candidate_count ?? "многих") + ")" : "") +
    (cacheHit ? " · локальный кэш браузера" : payload.cache_hit ? " · кэш API" : "") + ". OpenStreetMap.");
}

const overpassQueries: Partial<Record<LayerId, { title: string; max: number }>> = {
  "government-institutions": { title: "Государственные учреждения", max: 8 },
  "telephone-directory": { title: "Телефонные справочники", max: 1.5 },
  "places-and-landmarks": { title: "Места и достопримечательности", max: 3 },
};
const thematicAbort = new Map<LayerId, AbortController>();
const thematicIds = new Map<LayerId, number>();
const thematicBboxes = new Map<LayerId, string>();
async function refreshThematicLayer(id: LayerId): Promise<void> {
  const config = overpassQueries[id];
  if (!config || !active[id]) return;
  const rect = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid);
  if (!rect) { status("Не удалось определить область обзора.", true); return; }
  const west = rect.west * 180 / Math.PI, south = rect.south * 180 / Math.PI;
  const east = rect.east * 180 / Math.PI, north = rect.north * 180 / Math.PI;
  const width = east - west, height = north - south;
  if (width <= 0 || width > config.max || height > config.max) {
    thematicAbort.get(id)?.abort();
    thematicIds.set(id, (thematicIds.get(id) ?? 0) + 1);
    thematicBboxes.delete(id);
    const previous = sources.get(id);
    if (previous) { await viewer.dataSources.remove(previous, true); sources.delete(id); }
    status("Приблизьте глобус до региона (область обзора до " + config.max + "°).");
    return;
  }
  const bbox = [south, west, north, east].map(v => v.toFixed(2)).join(",");
  if (bbox === thematicBboxes.get(id) && sources.has(id)) return;
  thematicAbort.get(id)?.abort();
  const controller = new AbortController();
  thematicAbort.set(id, controller);
  const requestId = (thematicIds.get(id) ?? 0) + 1;
  thematicIds.set(id, requestId);
  status("Загружаем: " + config.title + "…");
  const fetched = await fetchSatoryOsm(id as SatoryOsmLayer, bbox, controller.signal);
  if (!fetched) return;
  const { payload, cacheHit } = fetched;
  if (thematicIds.get(id) !== requestId || !active[id]) return;
  if (!Array.isArray(payload.elements)) throw new Error("Satory API вернул некорректные данные.");
  let elements = payload.elements;
  let wasTruncated = payload.truncated === true;
  if (id === "telephone-directory") {
    const selection = selectPublicPhoneDirectoryElements(elements);
    elements = selection.elements;
    wasTruncated = wasTruncated || selection.wasTruncated;
  } else {
    wasTruncated = wasTruncated || elements.length > 5000;
    elements = elements.slice(0, 5000);
  }
  const collection = overpassCollection(elements) as {
    features: Array<{ properties: Record<string, unknown> }>;
  };
  for (const feature of collection.features) {
    feature.properties.category = config.title;
    const tags = feature.properties;
    tags.description = tags.description ?? tags["description:en"] ?? "";
    tags.website = tags.website ?? "";
    tags.wikidata = tags.wikidata ?? "";
    tags.opening_hours = tags.opening_hours ?? "";
    tags.phone = tags.phone ?? "";
    tags.contact_phone = tags.contact_phone ?? "";
    tags.fax = tags.fax ?? "";
    tags.phone_directory_scope = id === "telephone-directory" ? "public business / institution POI only" : "";
  }
  const style = styles[id];
  const source = await GeoJsonDataSource.load(collection, {
    clampToGround: true, markerColor: style.color, markerSize: style.size,
    stroke: style.color, fill: style.color.withAlpha(0.18), strokeWidth: 2,
  });
  if (thematicIds.get(id) !== requestId || !active[id]) return;
  const previous = sources.get(id);
  if (previous) await viewer.dataSources.remove(previous, true);
  await viewer.dataSources.add(source);
  sources.set(id, source);
  thematicBboxes.set(id, bbox);
  status(config.title + ": " + collection.features.length +
    (wasTruncated ? " (первые 5 000)" : "") +
    (cacheHit ? " · локальный кэш браузера" : payload.cache_hit ? " · кэш API" : "") + ". OpenStreetMap.");
}

async function setLayer(id: LayerId, enabled: boolean): Promise<void> {
  active[id] = enabled;
  if (!enabled) {
    if (id === "industrial-sites") {
      industrialAbort?.abort(); industrialRequestId += 1; lastBbox = "";
    }
    if (overpassQueries[id]) { thematicAbort.get(id)?.abort(); thematicIds.set(id, (thematicIds.get(id) ?? 0) + 1); thematicBboxes.delete(id); }
    const previous = sources.get(id);
    if (previous) { await viewer.dataSources.remove(previous, true); sources.delete(id); }
    status("Слой выключен.");
    return;
  }
  if (id === "industrial-sites") { await refreshIndustrial(); return; }
  if (overpassQueries[id]) { await refreshThematicLayer(id); return; }
  if (sources.has(id)) return;
  const base = urls[id];
  if (!base) throw new Error("Для слоя не настроен источник данных");
  status("Загружаем слой: " + id + "…");
  const source = await GeoJsonDataSource.load(
    id === "mineral-resources" || id === "economic-zones" ? arcGisUrl(base) : base,
    { clampToGround: true, markerColor: styles[id].color, markerSize: styles[id].size,
      stroke: styles[id].color, fill: styles[id].color.withAlpha(0.18), strokeWidth: 2 },
  );
  if (!active[id]) return;
  await viewer.dataSources.add(source);
  sources.set(id, source);
  status("Слой загружен: " + id + ".");
}
document.querySelectorAll<HTMLInputElement>("[data-layer]").forEach((input) => {
  input.addEventListener("change", () => {
    const id = input.dataset.layer as LayerId;
    void setLayer(id, input.checked).catch((error: unknown) => {
      input.checked = false; active[id] = false;
      status("Не удалось загрузить слой: " + (error instanceof Error ? error.message : "Unknown error"), true);
    });
  });
});
const signInButton = document.querySelector<HTMLButtonElement>("#sign-in");
if (signInButton) {
  signInButton.disabled = !isOidcConfigured();
  signInButton.title = isOidcConfigured()
    ? "Войти через OpenID Connect"
    : "Настройте VITE_OIDC_ISSUER и VITE_OIDC_CLIENT_ID";
  signInButton.addEventListener("click", () => {
    if (getAccessToken()) {
      signOut();
      void clearAuthenticatedMapData();
      signInButton.textContent = "Войти";
      signInButton.title = "Локальная сессия завершена";
      status("Вы вышли из Satory на этом устройстве.");
      return;
    }
    void beginSignIn().catch((error: unknown) =>
      status("Ошибка входа: " + (error instanceof Error ? error.message : "OIDC error"), true));
  });
}
void completeSignIn().then((signedIn) => {
  if (signedIn && signInButton) {
    signInButton.textContent = "Выйти";
    signInButton.title = "Завершить локальную сессию Satory";
  }
}).catch((error: unknown) => {
  status("Ошибка OIDC callback: " + (error instanceof Error ? error.message : "Unknown error"), true);
});
document.querySelector<HTMLButtonElement>("#home-view")?.addEventListener("click", () => viewer.camera.flyHome(1.2));
viewer.camera.moveEnd.addEventListener(() => {
  const center = viewer.camera.positionCartographic;
  const label = document.querySelector<HTMLDivElement>("#coordinates");
  if (label) label.textContent = "CAMERA · " + (center.latitude * 180 / Math.PI).toFixed(2) +
    "° / " + (center.longitude * 180 / Math.PI).toFixed(2) + "°";
  if (active["industrial-sites"]) void refreshIndustrial().catch((error: unknown) =>
    status("Не удалось обновить предприятия: " + (error instanceof Error ? error.message : "Unknown error"), true));
  for (const id of ["government-institutions", "places-and-landmarks", "telephone-directory"] as const) {
    if (active[id]) void refreshThematicLayer(id).catch((error: unknown) =>
      status("Не удалось обновить слой: " + (error instanceof Error ? error.message : "Unknown error"), true));
  }
});
window.addEventListener("beforeunload", () => { industrialAbort?.abort(); for (const controller of thematicAbort.values()) controller.abort(); viewer.destroy(); }, { once: true });
