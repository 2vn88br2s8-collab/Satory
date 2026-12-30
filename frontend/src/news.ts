import {
  Color, GeoJsonDataSource, type Viewer,
} from "cesium";
import { getAccessToken, signOut } from "./oidc";

type NewsItem = {
  event_id: string | null;
  title: string;
  description: string | null;
  event_type: string;
  event_status: string;
  occurred_from: string | null;
  occurred_to: string | null;
  published_at: string | null;
  collected_at: string;
  language: string | null;
  source: {
    id: string;
    name: string;
    url: string | null;
    country_code: string | null;
    reliability_grade: string | null;
  };
  location: {
    geometry: { type: string; coordinates: unknown };
    role: string | null;
    precision: string | null;
    accuracy_m: number | null;
  } | null;
};
type NewsResponse = { count: number; items: NewsItem[] };

let panel: HTMLElement | null = null;
let activeSource: GeoJsonDataSource | null = null;
let requestController: AbortController | null = null;
let factCheckController: AbortController | null = null;
let coverageController: AbortController | null = null;

function escapeHtml(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character] ?? character);
}
function safeExternalUrl(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch { return null; }
}
function dateLabel(value: string | null): string {
  if (!value) return "Время не указано";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Время не указано" : parsed.toLocaleString();
}
function setStatus(message: string, error = false): void {
  const node = panel?.querySelector<HTMLElement>("[data-news-status]");
  if (node) {
    node.textContent = message;
    node.dataset.state = error ? "error" : "info";
  }
}
function makeQuery(viewer: Viewer): URLSearchParams {
  const root = panel;
  const params = new URLSearchParams({ limit: "60" });
  if (!root) return params;
  const q = root.querySelector<HTMLInputElement>('[name="q"]')?.value.trim();
  const eventType = root.querySelector<HTMLSelectElement>('[name="event_type"]')?.value;
  const country = root.querySelector<HTMLInputElement>('[name="country"]')?.value.trim();
  const source = root.querySelector<HTMLInputElement>('[name="source"]')?.value.trim();
  const start = root.querySelector<HTMLInputElement>('[name="start_at"]')?.value;
  const end = root.querySelector<HTMLInputElement>('[name="end_at"]')?.value;
  const geo = root.querySelector<HTMLInputElement>('[name="geolocated_only"]')?.checked;
  const currentView = root.querySelector<HTMLInputElement>('[name="current_view_only"]')?.checked;
  if (q) params.set("q", q);
  if (source) params.set("source", source);
  if (eventType) params.set("event_type", eventType);
  if (/^[A-Za-z]{2}$/.test(country ?? "")) params.set("country_code", country!.toUpperCase());
  if (start) params.set("start_at", new Date(start + "T00:00:00Z").toISOString());
  if (end) params.set("end_at", new Date(end + "T23:59:59Z").toISOString());
  if (geo) params.set("geolocated_only", "true");
  if (currentView) {
    const rectangle = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid);
    if (rectangle) {
      params.set("west", String(rectangle.west * 180 / Math.PI));
      params.set("south", String(rectangle.south * 180 / Math.PI));
      params.set("east", String(rectangle.east * 180 / Math.PI));
      params.set("north", String(rectangle.north * 180 / Math.PI));
    }
  }
  return params;
}
async function loadNews(viewer: Viewer, apiBaseUrl: string): Promise<void> {
  if (!panel) return;
  requestController?.abort();
  const controller = new AbortController();
  requestController = controller;
  const token = getAccessToken();
  if (!token) {
    setStatus("Для новостной ленты войдите в Satory.", true);
    renderItems([], viewer, apiBaseUrl);
    await clearNewsMap(viewer);
    return;
  }
  setStatus("Собираем публикации из подключённых источников…");
  const query = makeQuery(viewer);
  try {
    const response = await fetch(apiBaseUrl + "/api/v1/news/events?" + query.toString(), {
      method: "GET",
      headers: { Accept: "application/json", Authorization: "Bearer " + token },
      credentials: "omit",
      signal: controller.signal,
    });
    if (response.status === 401) {
      signOut();
      await clearNewsMap(viewer);
      setStatus("Сессия истекла. Войдите снова.", true);
      return;
    }
    if (!response.ok) throw new Error("News API: HTTP " + response.status);
    const payload = await response.json() as NewsResponse;
    if (controller.signal.aborted) return;
    renderItems(payload.items, viewer, apiBaseUrl);
    await renderGeo(viewer, payload.items);
    setStatus("Публикаций: " + payload.count + " · с координатами: " +
      payload.items.filter((item) => item.location?.geometry).length);
  } catch (error) {
    if (controller.signal.aborted) return;
    setStatus(error instanceof Error ? error.message : "Не удалось загрузить новости.", true);
    renderItems([], viewer, apiBaseUrl);
  }
}
type FactCheckItem = {
  claim_text: string | null;
  claimant: string | null;
  claim_date: string | null;
  review_title: string | null;
  review_url: string | null;
  review_date: string | null;
  publisher_name: string | null;
  publisher_site: string | null;
  rating_text: string | null;
  language_code: string | null;
};
async function loadFactChecks(apiBaseUrl: string): Promise<void> {
  const root = panel;
  const output = root?.querySelector<HTMLElement>("[data-factcheck-results]");
  const status = root?.querySelector<HTMLElement>("[data-factcheck-status]");
  if (!root || !output || !status) return;
  factCheckController?.abort();
  const controller = new AbortController();
  factCheckController = controller;
  const token = getAccessToken();
  if (!token) {
    status.textContent = "Для проверки утверждений войдите в Satory.";
    output.replaceChildren();
    return;
  }
  const query = root.querySelector<HTMLInputElement>('[name="factcheck_q"]')?.value.trim();
  const site = root.querySelector<HTMLInputElement>('[name="factcheck_site"]')?.value.trim();
  if (!query && !site) {
    status.textContent = "Введите утверждение или домен фактчекера.";
    return;
  }
  const params = new URLSearchParams({ page_size: "20" });
  if (query) params.set("q", query);
  if (site) params.set("publisher_site", site);
  const language = root.querySelector<HTMLInputElement>('[name="factcheck_language"]')?.value.trim();
  if (language) params.set("language_code", language);
  status.textContent = "Ищем независимые проверки ClaimReview…";
  try {
    const response = await fetch(apiBaseUrl + "/api/v1/fact-check/search?" + params, {
      headers: { Accept: "application/json", Authorization: "Bearer " + token },
      credentials: "omit",
      signal: controller.signal,
    });
    if (response.status === 401) {
      signOut();
      status.textContent = "Сессия истекла. Войдите снова.";
      return;
    }
    if (!response.ok) {
      const detail = await response.json().catch(() => ({})) as { detail?: string };
      throw new Error(detail.detail || "Fact-check API: HTTP " + response.status);
    }
    const payload = await response.json() as {
      count: number; items: FactCheckItem[]; notice: string;
    };
    if (controller.signal.aborted) return;
    output.innerHTML = payload.items.length ? payload.items.map((item) => {
      const url = safeExternalUrl(item.review_url);
      return '<article class="factcheck-item"><div class="news-meta"><b>' +
        escapeHtml(item.publisher_name || item.publisher_site || "Фактчекер") +
        '</b><time>' + escapeHtml(dateLabel(item.review_date)) + '</time></div><h4>' +
        escapeHtml(item.review_title || item.claim_text || "Проверка утверждения") +
        '</h4><p class="factcheck-claim">' + escapeHtml(item.claim_text || "Текст утверждения не указан") +
        '</p><p><b>Оценка издателя:</b> ' +
        escapeHtml(item.rating_text || "не указана") + '</p>' +
        (item.claimant ? '<small>Автор утверждения: ' + escapeHtml(item.claimant) + '</small>' : "") +
        (url ? '<a href="' + escapeHtml(url) +
          '" target="_blank" rel="noopener noreferrer">Читать проверку ↗</a>' : "") +
        '</article>';
    }).join("") : '<p class="news-empty">Совпадающих проверок не найдено.</p>';
    status.textContent = "Найдено проверок: " + payload.count +
      ". Оценки принадлежат самим издателям; единого вердикта Satory нет.";
  } catch (error) {
    if (controller.signal.aborted) return;
    status.textContent = error instanceof Error ? error.message : "Ошибка поиска фактчеков.";
  }
}
type CoverageItem = {
  title: string | null;
  url: string | null;
  relation_types: string[];
  source: { name: string; publisher_name: string; country_code: string | null; reliability_grade: string | null };
};
async function loadEventCoverage(eventId: string, apiBaseUrl: string): Promise<void> {
  const output = panel?.querySelector<HTMLElement>("[data-event-coverage]");
  if (!output) return;
  coverageController?.abort();
  const controller = new AbortController();
  coverageController = controller;
  const token = getAccessToken();
  if (!token) { output.textContent = "Для просмотра источников войдите в Satory."; return; }
  output.textContent = "Собираем публикации и проверяем разнообразие источников…";
  try {
    const response = await fetch(apiBaseUrl + "/api/v1/news/events/" + encodeURIComponent(eventId) + "/coverage", {
      headers: { Accept: "application/json", Authorization: "Bearer " + token },
      credentials: "omit", signal: controller.signal,
    });
    if (response.status === 401) { signOut(); output.textContent = "Сессия истекла. Войдите снова."; return; }
    if (!response.ok) throw new Error("Coverage API: HTTP " + response.status);
    const payload = await response.json() as { publication_count: number; source_count: number; publisher_count: number; items: CoverageItem[]; interpretation: string };
    if (controller.signal.aborted) return;
    output.innerHTML = '<h3>Источники события</h3><p><b>Публикаций:</b> ' + payload.publication_count + ' · <b>источников:</b> ' + payload.source_count + ' · <b>издателей:</b> ' + payload.publisher_count + '</p>' +
      payload.items.map((item) => {
        const url = safeExternalUrl(item.url);
        return '<article class="factcheck-item"><div class="news-meta"><b>' + escapeHtml(item.source.publisher_name || item.source.name) + '</b><span>' + escapeHtml(item.relation_types.join(" · ") || "reports") + '</span></div><h4>' + escapeHtml(item.title || "Публикация") + '</h4><p>' + escapeHtml(item.source.country_code || "GLOBAL") + ' · надёжность ' + escapeHtml(item.source.reliability_grade || "не оценена") + '</p>' +
          (url ? '<a href="' + escapeHtml(url) + '" target="_blank" rel="noopener noreferrer">Первоисточник ↗</a>' : "") + '</article>';
      }).join("") + '<p class="news-empty">' + escapeHtml(payload.interpretation) + '</p>';
  } catch (error) {
    if (!controller.signal.aborted) output.textContent = error instanceof Error ? error.message : "Не удалось загрузить источники.";
  }
}
function renderItems(items: NewsItem[], viewer: Viewer, apiBaseUrl: string): void {
  const root = panel?.querySelector<HTMLElement>("[data-news-feed]");
  if (!root) return;
  if (!items.length) {
    root.innerHTML = '<p class="news-empty">Нет публикаций по выбранным фильтрам. Проверьте период или подключённые источники.</p>';
    return;
  }
  root.innerHTML = items.map((item, index) => {
    const time = item.published_at ?? item.occurred_from ?? item.collected_at;
    const location = item.location
      ? '<span class="news-geo">ГЕОПРИВЯЗКА · ' + escapeHtml(item.location.precision ?? item.location.role ?? "есть") + '</span>'
      : '<span class="news-no-geo">БЕЗ КООРДИНАТ</span>';
    const sourceUrl = safeExternalUrl(item.source.url);
    return `<article class="news-item">
      <div class="news-meta"><span>${escapeHtml(item.event_type || "Событие")}</span><time>${escapeHtml(dateLabel(time))}</time></div>
      <h3>${escapeHtml(item.title)}</h3>
      <p>${escapeHtml(item.description || "Краткое описание отсутствует. Откройте первоисточник.")}</p>
      <div class="news-source"><b>${escapeHtml(item.source.name)}</b><span>${escapeHtml(item.source.country_code || "GLOBAL")} · надёжность ${escapeHtml(item.source.reliability_grade || "не оценена")}</span></div>
      <div class="news-foot">${location}<button type="button" data-news-item="${index}" ${item.location ? "" : "disabled"}>На карте</button>
      ${sourceUrl ? '<a href="' + escapeHtml(sourceUrl) + '" target="_blank" rel="noopener noreferrer">Первоисточник ↗</a>' : ""}
      ${item.event_id ? '<button type="button" data-news-coverage="' + index + '">Источники события</button>' : ""}</div>
    </article>`;
  }).join("");
  root.querySelectorAll<HTMLButtonElement>("[data-news-item]").forEach((button) => {
    button.addEventListener("click", () => {
      const item = items[Number(button.dataset.newsItem)];
      if (item?.location) {
        const entity = activeSource?.entities.values.find((candidate) =>
          candidate.id === "news-" + Number(button.dataset.newsItem));
        if (entity) void viewer.flyTo(entity);
      }
    });
  });
  root.querySelectorAll<HTMLButtonElement>("[data-news-coverage]").forEach((button) => {
    button.addEventListener("click", () => {
      const item = items[Number(button.dataset.newsCoverage)];
      if (item?.event_id) void loadEventCoverage(item.event_id, apiBaseUrl);
    });
  });

}
async function renderGeo(viewer: Viewer, items: NewsItem[]): Promise<void> {
  const features = items.flatMap((item, index) => item.location?.geometry ? [{
    type: "Feature" as const,
    id: "news-" + index,
    properties: {
      event_id: item.event_id,
      title: item.title,
      source: item.source.name,
      published_at: item.published_at,
    },
    geometry: item.location.geometry,
  }] : []);
  if (activeSource) await viewer.dataSources.remove(activeSource, true);
  activeSource = null;
  if (!features.length) return;
  const source = await GeoJsonDataSource.load({
    type: "FeatureCollection", features,
  }, {
    clampToGround: true,
    markerColor: Color.fromCssColorString("#e6e6e6"),
    markerSize: 10,
    stroke: Color.fromCssColorString("#c4c4c4"),
    fill: Color.fromCssColorString("#b0b0b0").withAlpha(0.18),
    strokeWidth: 2,
  });
  activeSource = source;
  await viewer.dataSources.add(source);
}
export async function clearNewsMap(viewer: Viewer): Promise<void> {
  requestController?.abort();
  coverageController?.abort();
  if (activeSource) await viewer.dataSources.remove(activeSource, true);
  activeSource = null;
}

export function mountNewsPanel(viewer: Viewer, apiBaseUrl: string): void {
  const header = document.querySelector<HTMLElement>(".topbar");
  const shell = document.querySelector<HTMLElement>(".shell");
  if (!header || !shell || panel) return;
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "news-trigger";
  trigger.textContent = "Новости";
  trigger.setAttribute("aria-expanded", "false");
  header.insertBefore(trigger, header.querySelector("#sign-in"));

  panel = document.createElement("aside");
  panel.className = "news-panel";
  panel.hidden = true;
  panel.setAttribute("aria-label", "Новости и события");
  panel.innerHTML = `
    <header class="news-header"><div><span class="news-kicker">SATORY / NEWS INTELLIGENCE</span><h2>Новости и события</h2></div>
      <button type="button" class="news-close" aria-label="Закрыть новости">×</button></header>
    <form class="news-filters" data-news-filters>
      <label>Поиск<input name="q" type="search" placeholder="Событие, место, организация…" maxlength="300"></label>
      <label>Источник<input name="source" placeholder="Название СМИ или организации…" maxlength="120"></label>
      <div class="news-filter-grid">
        <label>Категория<select name="event_type"><option value="">Все категории</option>
          <option value="geospatial_event">Геособытия</option><option value="earthquake">Землетрясения</option>
          <option value="weather_alert">Погодные предупреждения</option><option value="conflict">Конфликты</option>
          <option value="political">Политика</option><option value="economic">Экономика</option></select></label>
        <label>Страна<input name="country" maxlength="2" placeholder="UA"></label>
        <label>С даты<input name="start_at" type="date"></label>
        <label>По дату<input name="end_at" type="date"></label>
      </div>
      <label class="news-check"><input name="geolocated_only" type="checkbox"> Только события с геопривязкой</label>
      <label class="news-check"><input name="current_view_only" type="checkbox"> Только в текущей области глобуса</label>
      <button type="submit">Применить фильтры</button>
    </form>
    <section class="news-factcheck" aria-label="Проверка утверждений">
      <h3>Проверка утверждений</h3>
      <form data-factcheck-form>
        <label>Утверждение<input name="factcheck_q" type="search" maxlength="300"
          placeholder="Вставьте проверяемое утверждение…"></label>
        <div class="news-filter-grid">
          <label>Фактчекер (домен)<input name="factcheck_site" list="factcheck-platforms" maxlength="253"
            placeholder="например, stopfake.org"></label>
          <datalist id="factcheck-platforms">
            <option value="factcheck.org"></option><option value="politifact.com"></option>
            <option value="snopes.com"></option><option value="fullfact.org"></option>
            <option value="stopfake.org"></option><option value="leadstories.com"></option>
            <option value="healthfeedback.org"></option><option value="pesacheck.org"></option>
            <option value="factly.in"></option><option value="chequeado.com"></option>
          </datalist>
          <label>Язык<input name="factcheck_language" maxlength="35" placeholder="uk, en, ru"></label>
        </div>
        <button type="submit">Найти независимые проверки</button>
      </form>
      <div class="news-status" data-factcheck-status role="status" aria-live="polite">
        Поиск по базе ClaimReview; требуется ключ Google Fact Check Tools API.
      </div>
      <div data-factcheck-results></div>
    </section>
    <section class="news-coverage" data-event-coverage aria-live="polite"></section>
    <div class="news-status" data-news-status role="status" aria-live="polite">Лента ещё не загружена.</div>
    <div class="news-feed" data-news-feed aria-live="polite"></div>`;
  shell.append(panel);
  trigger.addEventListener("click", () => {
    if (!panel) return;
    const open = panel.hidden;
    panel.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
    if (open) void loadNews(viewer, apiBaseUrl);
  });
  panel.querySelector(".news-close")?.addEventListener("click", () => {
    if (!panel) return;
    panel.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
    requestController?.abort();
    factCheckController?.abort();
    coverageController?.abort();
  });
  panel.querySelector<HTMLFormElement>("[data-factcheck-form]")?.addEventListener("submit", (event) => {
    event.preventDefault();
    void loadFactChecks(apiBaseUrl);
  });
  panel.querySelector<HTMLFormElement>("[data-news-filters]")?.addEventListener("submit", (event) => {
    event.preventDefault();
    void loadNews(viewer, apiBaseUrl);
  });
}
