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

type LayerId = "earthquakes" | "weather-alerts";
const active: Record<LayerId, boolean> = {
  earthquakes: false,
  "weather-alerts": false,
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
  '<div class="section-title">СКОРО В КАТАЛОГЕ</div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Почвы и геология<small>ISRIC · FAO · OneGeology</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Спутниковые снимки<small>Copernicus · NASA · Landsat</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Пожары и катастрофы<small>NASA FIRMS · GDACS · EONET</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Гражданские тревоги<small>WMO CAP · национальные API</small></span><em>ПЛАН</em></div>' +
  '<div class="catalog-row"><span class="catalog-dot"></span><span>Авиация и море<small>NOTAM · AIS · порты</small></span><em>ПЛАН</em></div>' +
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
  skyAtmosphere: true,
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

async function setLayer(id: LayerId, enabled: boolean): Promise<void> {
  active[id] = enabled;
  if (!enabled) {
    const previous = sources.get(id);
    if (previous) {
      await viewer.dataSources.remove(previous, true);
      sources.delete(id);
    }
    return;
  }
  if (sources.has(id)) return;

  const urls: Record<LayerId, string> = {
    earthquakes:
      "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
    "weather-alerts": "https://api.weather.gov/alerts/active?status=actual",
  };
  const source = await GeoJsonDataSource.load(urls[id], {
    clampToGround: true,
    markerColor: id === "earthquakes" ? Color.ORANGE : Color.CYAN,
    markerSize: 9,
    stroke: Color.CYAN,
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
});

window.addEventListener("beforeunload", () => viewer.destroy(), { once: true });
