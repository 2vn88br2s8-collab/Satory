import {
  Cartesian3,
  Color,
  GeoJsonDataSource,
  ImageryLayer,
  OpenStreetMapImageryProvider,
  Viewer,
  createWorldTerrainAsync,
} from "cesium";
import "cesium/Build/Cesium/Widgets/widgets.css";
import "./style.css";

type LayerId = "earthquakes" | "weather-alerts" | "webcams";
const active: Record<LayerId, boolean> = {
  earthquakes: false,
  "weather-alerts": false,
  webcams: false,
};
const sources = new Map<LayerId, GeoJsonDataSource>();
const app = document.querySelector<HTMLDivElement>("#app");
if (!app) throw new Error("Application root is missing");

app.innerHTML =
  '<main class="shell">' +
  '<header class="topbar"><div class="brand"><span class="brand-mark">S</span><div><strong>SATORY</strong><small>GLOBAL INTELLIGENCE</small></div></div>' +
  '<div class="top-status"><span class="live-dot"></span> DATA PLATFORM <span class="status-muted">/ GLOBE PREVIEW</span></div>' +
  '<button class="icon-button" id="home-view" aria-label="Вернуться к глобусу">◎</button></header>' +
  '<section class="workspace"><aside class="sidebar"><div class="eyebrow">GLOBAL MONITORING</div><h1>Слои планеты</h1>' +
  '<p class="intro">Подключаемые источники данных. Включайте слои независимо друг от друга.</p>' +
  '<div class="section-title">ПРИРОДНЫЕ ЯВЛЕНИЯ</div>' +
  '<label class="layer-row"><span class="layer-icon quake">⌁</span><span><b>Землетрясения</b><small>USGS · GeoJSON · Global</small></span><input type="checkbox" data-layer="earthquakes"></label>' +
  '<label class="layer-row"><span class="layer-icon weather">☁</span><span><b>Погодные предупреждения</b><small>NWS · США · GeoJSON</small></span><input type="checkbox" data-layer="weather-alerts"></label>' +
  '<div class="section-title">КАМЕРЫ И УЛИЦЫ</div>' +
  '<label class="layer-row"><span class="layer-icon weather">◉</span><span><b>Публичные веб-камеры</b><small>Windy · по области экрана</small></span><input type="checkbox" data-layer="webcams"></label>' +
  '<div class="section-title">СКОРО В КАТАЛОГЕ</div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Почвы и геология<small>ISRIC · FAO · OneGeology</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Спутниковые снимки<small>Copernicus · NASA · Landsat</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Пожары и катастрофы<small>NASA FIRMS · GDACS · EONET</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Гражданские тревоги<small>WMO CAP · национальные API</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Авиация и море<small>NOTAM · AIS · порты</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Уличные фотоархивы<small>KartaView · история, не live</small></span><em>ПЛАН</em></div>' +
  '<div class="sidebar-foot"><b>ПРОИСХОЖДЕНИЕ ДАННЫХ</b><p>Каждый слой будет показывать источник, время обновления, покрытие, лицензию и качество.</p></div></aside>' +
  '<section class="globe-panel"><div id="globe" aria-label="Интерактивный трёхмерный глобус Земли"></div>' +
  '<div class="globe-label"><span class="live-dot"></span> EARTH / 3D</div><div class="coordinates" id="coordinates">WGS84 · GLOBAL VIEW</div>' +
  '<div class="timeline"><span>ИСТОРИЯ</span><input type="range" min="0" max="100" value="100" disabled /><span>СЕЙЧАС</span></div>' +
  '<div class="attribution">Imagery © OpenStreetMap contributors</div></section></section></main>';

const globeElement = document.querySelector<HTMLDivElement>("#globe");
if (!globeElement) throw new Error("Globe container is missing");

const viewer = new Viewer(globeElement, {
  animation: false,
  baseLayerPicker: false,
  fullscreenButton: false,
  geocoder: false,
  homeButton: false,
  infoBox: true,
  navigationHelpButton: false,
  sceneModePicker: false,
  selectionIndicator: true,
  timeline: false,
  vrButton: false,
  baseLayer: false,
  contextOptions: { webgl: { alpha: false, antialias: true } },
});

viewer.imageryLayers.add(
  new ImageryLayer(
    new OpenStreetMapImageryProvider({
      url: "https://tile.openstreetmap.org/",
      credit: "© OpenStreetMap contributors",
    }),
  ),
);
viewer.scene.globe.baseColor = Color.fromCssColorString("#17283a");
viewer.scene.backgroundColor = Color.fromCssColorString("#030812");
viewer.camera.setView({
  destination: Cartesian3.fromDegrees(18, 28, 22_000_000),
});

void createWorldTerrainAsync({
  requestWaterMask: true,
  requestVertexNormals: true,
})
  .then((terrain) => {
    if (!viewer.isDestroyed()) viewer.terrainProvider = terrain;
  })
  .catch(() => {
    const label = document.querySelector<HTMLDivElement>(".coordinates");
    if (label) label.textContent = "WGS84 · ELLIPSOID TERRAIN FALLBACK";
  });

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => {
    const entities: Record<string, string> = {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    };
    return entities[character] ?? character;
  });
}

function webcamZoom(): number {
  const height = viewer.camera.positionCartographic.height;
  if (height > 12_000_000) return 0;
  if (height > 6_000_000) return 1;
  if (height > 3_000_000) return 2;
  if (height > 1_000_000) return 3;
  return 4;
}

async function loadWebcamGeoJson(): Promise<object> {
  const rectangle = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid);
  if (!rectangle) throw new Error("Не удалось определить видимую область глобуса");
  const west = (rectangle.west * 180) / Math.PI;
  const south = (rectangle.south * 180) / Math.PI;
  const east = (rectangle.east * 180) / Math.PI;
  const north = (rectangle.north * 180) / Math.PI;
  if (west >= east) {
    throw new Error("Пересечение линии перемены дат пока не поддерживается для камер");
  }
  const query = new URLSearchParams({
    west: west.toFixed(5),
    south: south.toFixed(5),
    east: east.toFixed(5),
    north: north.toFixed(5),
    zoom: String(webcamZoom()),
  });
  const response = await fetch("/api/v1/map/webcams?" + query.toString(), {
    headers: { Accept: "application/json" },
    credentials: "include",
    cache: "no-store",
  });
  if (!response.ok) {
    if (response.status === 503) {
      throw new Error("Windy API не настроен: добавьте SATORY_WINDY_WEBCAMS_API_KEY на backend");
    }
    if (response.status === 401 || response.status === 403) {
      throw new Error("Для камер требуется авторизация в Satory");
    }
    throw new Error("API камер ответил HTTP " + response.status);
  }
  const payload = (await response.json()) as {
    webcams?: Array<{
      id?: string | null;
      title?: string | null;
      latitude: number;
      longitude: number;
      city?: string | null;
      region?: string | null;
      country?: string | null;
      status?: string | null;
      cluster_size?: number;
      last_updated_on?: string | null;
      image_url?: string | null;
      detail_url?: string | null;
      live_player_url?: string | null;
    }>;
  };
  const features = (payload.webcams ?? []).map((camera) => {
    const title = escapeHtml(camera.title ?? "Публичная камера");
    const place = escapeHtml(
      [camera.city, camera.region, camera.country].filter(Boolean).join(", "),
    );
    const updated = escapeHtml(camera.last_updated_on ?? "время обновления неизвестно");
    const detail = camera.detail_url ?? "https://www.windy.com/webcams";
    const image = camera.image_url && camera.detail_url
      ? '<a href="' + escapeHtml(detail) + '" target="_blank" rel="noopener noreferrer">' +
        '<img src="' + escapeHtml(camera.image_url) + '" alt="' + title +
        '" style="display:block;max-width:260px;width:100%;height:auto"></a>'
      : "";
    const player = camera.live_player_url
      ? '<p><a href="' + escapeHtml(camera.live_player_url) +
        '" target="_blank" rel="noopener noreferrer">Открыть плеер</a></p>'
      : "";
    const description =
      image + '<p><b>' + title + "</b></p><p>" + place + "</p>" +
      "<p>Обновлено: " + updated + "</p>" + player +
      '<p><a href="' + escapeHtml(detail) +
      '" target="_blank" rel="noopener noreferrer">Страница камеры Windy</a></p>' +
      '<small>Webcams provided by <a href="https://www.windy.com/" target="_blank" rel="noopener noreferrer">Windy.com</a></small>';
    return {
      type: "Feature",
      id: camera.id ?? undefined,
      properties: {
        name: title,
        description,
        cluster_size: camera.cluster_size ?? 1,
        status: camera.status ?? "unknown",
      },
      geometry: {
        type: "Point",
        coordinates: [camera.longitude, camera.latitude],
      },
    };
  });
  return { type: "FeatureCollection", features };
}

let webcamRefreshInFlight = false;

async function refreshWebcams(): Promise<void> {
  if (!active.webcams || webcamRefreshInFlight) return;
  webcamRefreshInFlight = true;
  try {
    await setLayer("webcams", true, true);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Unknown error";
    const label = document.querySelector<HTMLDivElement>(".coordinates");
    if (label) label.textContent = "WEBCAMS · " + message;
  } finally {
    webcamRefreshInFlight = false;
  }
}

async function setLayer(id: LayerId, enabled: boolean, refresh = false): Promise<void> {
  active[id] = enabled;
  if (!enabled) {
    const previous = sources.get(id);
    if (previous) {
      await viewer.dataSources.remove(previous, true);
      sources.delete(id);
    }
    return;
  }
  if (sources.has(id) && !refresh) return;
  if (refresh) {
    const previous = sources.get(id);
    if (previous) {
      await viewer.dataSources.remove(previous, true);
      sources.delete(id);
    }
  }

  const urls: Partial<Record<LayerId, string>> = {
    earthquakes:
      "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
    "weather-alerts": "https://api.weather.gov/alerts/active?status=actual",
  };
  const data = id === "webcams" ? await loadWebcamGeoJson() : urls[id];
  if (!data) throw new Error("Источник слоя не настроен");
  const source = await GeoJsonDataSource.load(data, {
    clampToGround: true,
    markerColor:
      id === "earthquakes"
        ? Color.ORANGE
        : id === "webcams"
          ? Color.LIME
          : Color.CYAN,
    markerSize: id === "webcams" ? 11 : 9,
    stroke: id === "webcams" ? Color.LIME : Color.CYAN,
    fill: Color.CYAN.withAlpha(0.16),
    strokeWidth: 2,
  });
  if (!active[id]) return;
  await viewer.dataSources.add(source);
  sources.set(id, source);
}

document.querySelectorAll<HTMLInputElement>("[data-layer]").forEach((input) => {
  input.addEventListener("change", () => {
    const id = input.dataset.layer as LayerId;
    void setLayer(id, input.checked).catch((error: unknown) => {
      input.checked = false;
      active[id] = false;
      const message = error instanceof Error ? error.message : "Unknown error";
      window.alert("Не удалось загрузить слой: " + message);
    });
  });
});

document.querySelector<HTMLButtonElement>("#home-view")?.addEventListener("click", () => {
  viewer.camera.flyHome(1.2);
});

viewer.camera.moveEnd.addEventListener(() => {
  const center = viewer.camera.positionCartographic;
  const lat = (center.latitude * 180) / Math.PI;
  const lon = (center.longitude * 180) / Math.PI;
  const node = document.querySelector<HTMLDivElement>("#coordinates");
  if (node) node.textContent = "CAMERA · " + lat.toFixed(2) + "° / " + lon.toFixed(2) + "°";
  if (active.webcams) void refreshWebcams();
});

const webcamRefreshTimer = window.setInterval(() => {
  void refreshWebcams();
}, 8 * 60 * 1000);

window.addEventListener("beforeunload", () => {
  window.clearInterval(webcamRefreshTimer);
  viewer.destroy();
}, { once: true });
