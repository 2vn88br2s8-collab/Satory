import "./shade-home.css";

type ShadeTab = { id: string; title: string; url: string };

class ShadeApiError extends Error {
  constructor(message: string, readonly statusCode: number) {
    super(message);
    this.name = "ShadeApiError";
  }
}

const API = "/api/v1/shade";
const ONION_HOST = /^[a-z2-7]{56}\.onion$/;

function normalizeOnionUrl(value: string): string {
  const candidate = value.includes("://") ? value.trim() : "http://" + value.trim();
  const url = new URL(candidate);
  if (
    !["http:", "https:"].includes(url.protocol) ||
    !ONION_HOST.test(url.hostname.toLowerCase()) ||
    url.username || url.password ||
    (url.port && url.port !== "80" && url.port !== "443")
  ) {
    throw new Error("Нужен корректный v3 .onion адрес (порт 80 или 443).");
  }
  return url.toString();
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(API + path, {
    ...init,
    headers,
    credentials: "same-origin",
    cache: "no-store",
  });
  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json() as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch {
      // Keep the status-only message when the response is not JSON.
    }
    const message = response.status === 401 || response.status === 410
      ? "Сессия Shade истекла. Создайте новую сессию."
      : detail || "Shade API: HTTP " + response.status;
    throw new ShadeApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export function mountShadeLanding(root: HTMLElement): void {
  root.innerHTML = `
    <main class="shade-app">
      <div class="shade-space" aria-hidden="true"><div class="shade-orbit"></div><div class="shade-world"></div></div>
      <header class="shade-header">
        <a class="shade-brand" href="/shade" aria-label="Satori Shade home"><span class="shade-brand-orbit"></span><span><b>SATORI <i>SHADE</i></b><small>BEYOND THE EVENT HORIZON</small></span></a>
        <div class="shade-header-actions"><span class="shade-privacy"><i></i> PRIVATE SESSION</span><button id="shade-new-identity" class="shade-quiet" type="button" disabled>New identity</button></div>
      </header>
      <section class="shade-main">
        <div class="shade-intro"><p class="shade-kicker">A PRIVATE WINDOW INTO THE DEEP WEB</p><h1>Beyond the<br><em>event horizon.</em></h1><p class="shade-copy">Открывайте onion-сайты в изолированном браузере. Без аккаунта и локальной установки Tor.</p></div>
        <section class="shade-browser" aria-label="Satori Shade browser">
          <div class="shade-browser-top">
            <div class="shade-window-dots"><i></i><i></i><i></i></div>
            <div class="shade-tabbar" id="shade-tabs" aria-label="Browser tabs"></div>
            <button id="shade-add-tab" class="shade-add-tab" type="button" aria-label="New tab" disabled>+</button>
          </div>
          <form id="shade-navigation" class="shade-navigation">
            <span class="shade-lock" aria-hidden="true">◈</span>
            <label class="shade-sr-only" for="shade-url">Onion address</label>
            <input id="shade-url" type="text" inputmode="url" autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="Enter a v3 .onion address" />
            <button type="submit" id="shade-go" disabled>GO <span aria-hidden="true">↗</span></button>
          </form>
          <div class="shade-viewport" id="shade-viewport">
            <div class="shade-empty" id="shade-empty"><div class="shade-empty-symbol">◉</div><h2>Your private window</h2><p>Введите v3 .onion адрес, чтобы начать защищённый сеанс.</p><button id="shade-start" type="button">Start private session</button></div>
            <img id="shade-screen" alt="Remote onion browser viewport" draggable="false" hidden />
            <div class="shade-loading" id="shade-loading" hidden><span></span> CONNECTING THROUGH TOR</div>
          </div>
          <div class="shade-browser-bottom">
            <span id="shade-status" role="status" aria-live="polite">SESSION NOT STARTED</span>
            <form id="shade-text-input" class="shade-text-input"><label class="shade-sr-only" for="shade-type">Type into page</label><input id="shade-type" type="text" autocomplete="off" placeholder="Type into page…" disabled /><button type="submit" disabled aria-label="Send text">↵</button></form>
            <button id="shade-close" class="shade-close" type="button" disabled>End session</button>
          </div>
        </section>
        <p class="shade-disclaimer">Shade is a remote browser service, not a guarantee of absolute anonymity. Do not use it as a substitute for Tor Browser when stronger user-controlled anonymity is required.</p>
      </section>
      <footer class="shade-footer"><span>NO ACCOUNT REQUIRED</span><span>DISPOSABLE BROWSER RUNTIME</span><span>PRIVACY BY DEFAULT</span></footer>
    </main>`;

  const $ = <T extends HTMLElement>(selector: string) => root.querySelector<T>(selector);
  const status = $("#shade-status");
  const tabsNode = $("#shade-tabs");
  const viewport = $("#shade-viewport");
  const empty = $("#shade-empty");
  const screen = $("#shade-screen") as HTMLImageElement | null;
  const loading = $("#shade-loading");
  const navigation = $("#shade-navigation") as HTMLFormElement | null;
  const urlInput = $("#shade-url") as HTMLInputElement | null;
  const startButton = $("#shade-start") as HTMLButtonElement | null;
  const addButton = $("#shade-add-tab") as HTMLButtonElement | null;
  const identityButton = $("#shade-new-identity") as HTMLButtonElement | null;
  const closeButton = $("#shade-close") as HTMLButtonElement | null;
  const typeForm = $("#shade-text-input") as HTMLFormElement | null;
  const typeInput = $("#shade-type") as HTMLInputElement | null;
  const goButton = $("#shade-go") as HTMLButtonElement | null;
  if (!status || !tabsNode || !viewport || !empty || !screen || !loading ||
      !navigation || !urlInput || !startButton || !addButton || !identityButton ||
      !closeButton || !typeForm || !typeInput || !goButton) return;

  let sessionActive = false;
  let tabs: ShadeTab[] = [];
  let activeTarget = "";
  let screenshotBusy = false;
  let screenshotGeneration = 0;
  let pollHandle = 0;
  let screenshotUrl = "";

  const setStatus = (message: string, error = false) => {
    status.textContent = message;
    status.dataset.state = error ? "error" : "ready";
  };
  const setControls = (active: boolean) => {
    sessionActive = active;
    addButton.disabled = !active;
    identityButton.disabled = !active;
    closeButton.disabled = !active;
    // Address validation must remain available before a session is created.
    goButton.disabled = false;
    typeInput.disabled = !active;
    const send = typeForm.querySelector<HTMLButtonElement>("button");
    if (send) send.disabled = !active;
  };
  const releaseScreenshot = () => {
    if (screenshotUrl) URL.revokeObjectURL(screenshotUrl);
    screenshotUrl = "";
    screen.removeAttribute("src");
  };
  const showEmpty = (message?: string) => {
    releaseScreenshot();
    screen.hidden = true;
    empty.hidden = false;
    if (message) {
      const paragraph = empty.querySelector("p");
      if (paragraph) paragraph.textContent = message;
    }
  };
  const renderTabs = () => {
    tabsNode.replaceChildren();
    for (const tab of tabs) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "shade-tab" + (tab.id === activeTarget ? " is-active" : "");
      button.textContent = tab.title || "New tab";
      button.title = tab.url || "Blank tab";
      button.addEventListener("click", () => {
        activeTarget = tab.id;
        screenshotGeneration += 1;
        urlInput.value = tab.url.startsWith("http") ? tab.url : "";
        renderTabs();
        void refreshScreenshot();
      });
      tabsNode.append(button);
    }
  };
  const loadTabs = async () => {
    const payload = await request<{ tabs: ShadeTab[] }>("/browser/tabs");
    tabs = Array.isArray(payload.tabs) ? payload.tabs : [];
    if (!tabs.some(tab => tab.id === activeTarget)) activeTarget = tabs[0]?.id ?? "";
    if (!activeTarget) {
      const created = await request<{ id?: string }>("/browser/tabs", { method: "POST" });
      if (created.id) {
        activeTarget = created.id;
        const next = await request<{ tabs: ShadeTab[] }>("/browser/tabs");
        tabs = Array.isArray(next.tabs) ? next.tabs : [];
      }
    }
    renderTabs();
    const active = tabs.find(tab => tab.id === activeTarget);
    if (active?.url?.startsWith("http")) urlInput.value = active.url;
  };
  const refreshScreenshot = async () => {
    if (!sessionActive || !activeTarget || screenshotBusy) return;
    screenshotBusy = true;
    const targetId = activeTarget;
    const generation = ++screenshotGeneration;
    try {
      const response = await fetch(API + "/browser/screenshot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_id: targetId }),
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!response.ok) {
        if (response.status === 401 || response.status === 410) throw new Error("Сессия Shade истекла. Создайте новую сессию.");
        throw new Error("Не удалось обновить экран браузера (HTTP " + response.status + ").");
      }
      const contentType = response.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase();
      if (contentType !== "image/jpeg") throw new Error("Shade вернул некорректный формат снимка.");
      const blob = await response.blob();
      if (blob.size > 4 * 1024 * 1024) throw new Error("Снимок страницы слишком большой.");
      if (generation !== screenshotGeneration || targetId !== activeTarget) return;
      const nextUrl = URL.createObjectURL(blob);
      const previous = screenshotUrl;
      screenshotUrl = nextUrl;
      screen.src = nextUrl;
      screen.hidden = false;
      empty.hidden = true;
      if (previous) URL.revokeObjectURL(previous);
      setStatus("TOR BROWSER · CONNECTED");
    } catch (error) {
      const message = error instanceof Error ? error.message : "Shade browser unavailable";
      setStatus(message, true);
      if (message.startsWith("Сессия Shade истекла")) {
        setControls(false);
        if (pollHandle) window.clearInterval(pollHandle);
        pollHandle = 0;
        showEmpty(message);
      }
    } finally {
      screenshotBusy = false;
    }
  };
  const ensureSession = async () => {
    if (sessionActive) return;
    loading.hidden = false;
    startButton.disabled = true;
    setStatus("STARTING ISOLATED TOR SESSION…");
    let createdSession = false;
    try {
      try {
        await request("/session");
      } catch (error) {
        if (!(error instanceof ShadeApiError) || ![401, 410].includes(error.statusCode)) {
          throw error;
        }
        await request("/session", { method: "POST" });
        createdSession = true;
      }
      setControls(true);
      await loadTabs();
      await refreshScreenshot();
      if (pollHandle) window.clearInterval(pollHandle);
      pollHandle = window.setInterval(() => void refreshScreenshot(), 1800);
      setStatus("TOR BROWSER · CONNECTED");
    } catch (error) {
      let cleanupFailed = false;
      if (createdSession) {
        try {
          await request("/session", { method: "DELETE" });
        } catch {
          cleanupFailed = true;
        }
      }
      setControls(false);
      const message = error instanceof Error ? error.message : "Shade session unavailable";
      setStatus(
        message + (cleanupFailed ? " Не удалось завершить сессию автоматически." : ""),
        true,
      );
    } finally {
      loading.hidden = true;
      startButton.disabled = false;
    }
  };
  const navigate = async (raw: string) => {
    let target: string;
    try {
      target = normalizeOnionUrl(raw);
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Invalid onion address", true);
      urlInput.focus();
      return;
    }
    await ensureSession();
    if (!sessionActive) return;
    if (!activeTarget) {
      setStatus("Не удалось создать вкладку браузера.", true);
      return;
    }
    setStatus("LOADING ONION DESTINATION…");
    try {
      await request("/browser/navigate", {
        method: "POST",
        body: JSON.stringify({ target_id: activeTarget, url: target }),
      });
      urlInput.value = target;
      await refreshScreenshot();
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Navigation failed", true);
    }
  };

  navigation.addEventListener("submit", event => {
    event.preventDefault();
    void navigate(urlInput.value);
  });
  startButton.addEventListener("click", () => void ensureSession());
  addButton.addEventListener("click", async () => {
    try {
      const result = await request<{ id?: string }>("/browser/tabs", { method: "POST" });
      if (result.id) activeTarget = result.id;
      await loadTabs();
      await refreshScreenshot();
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not create tab", true);
    }
  });
  identityButton.addEventListener("click", async () => {
    identityButton.disabled = true;
    screenshotGeneration += 1;
    releaseScreenshot();
    try {
      await request("/session/identity", { method: "POST" });
      tabs = [];
      activeTarget = "";
      await loadTabs();
      await refreshScreenshot();
      setStatus("NEW IDENTITY · FRESH BROWSER SESSION");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Identity reset failed", true);
    } finally {
      identityButton.disabled = !sessionActive;
    }
  });
  closeButton.addEventListener("click", async () => {
    closeButton.disabled = true;
    screenshotGeneration += 1;
    releaseScreenshot();
    try {
      await request("/session", { method: "DELETE" });
      if (pollHandle) window.clearInterval(pollHandle);
      pollHandle = 0;
      tabs = [];
      activeTarget = "";
      renderTabs();
      setControls(false);
      showEmpty("Сессия завершена. Данные временного браузера удалены контроллером.");
      setStatus("SESSION ENDED");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not end session", true);
      closeButton.disabled = false;
    }
  });
  typeForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (!typeInput.value || !activeTarget) return;
    const text = typeInput.value;
    try {
      await request("/browser/input", {
        method: "POST",
        body: JSON.stringify({ target_id: activeTarget, action: { kind: "text", text } }),
      });
      await request("/browser/input", {
        method: "POST",
        body: JSON.stringify({ target_id: activeTarget, action: { kind: "key", key: "Enter" } }),
      });
      typeInput.value = "";
      await refreshScreenshot();
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Input failed", true);
    }
  });
  typeInput.addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      typeForm.requestSubmit();
    }
  });
  screen.addEventListener("click", event => {
    if (!sessionActive || !activeTarget) return;
    const rect = screen.getBoundingClientRect();
    const ratio = Math.min(rect.width / 1280, rect.height / 800);
    const renderedWidth = 1280 * ratio;
    const renderedHeight = 800 * ratio;
    const left = rect.left + (rect.width - renderedWidth) / 2;
    const top = rect.top + (rect.height - renderedHeight) / 2;
    const x = Math.max(0, Math.min(1279, (event.clientX - left) / ratio));
    const y = Math.max(0, Math.min(799, (event.clientY - top) / ratio));
    void request("/browser/input", {
      method: "POST",
      body: JSON.stringify({ target_id: activeTarget, action: { kind: "click", x, y } }),
    }).then(() => refreshScreenshot()).catch(error => {
      setStatus(error instanceof Error ? error.message : "Click failed", true);
    });
  });
  viewport.addEventListener("wheel", event => {
    if (!sessionActive || !activeTarget) return;
    event.preventDefault();
    void request("/browser/input", {
      method: "POST",
      body: JSON.stringify({
        target_id: activeTarget,
        action: { kind: "scroll", x: 640, y: 400, delta_y: Math.max(-5000, Math.min(5000, event.deltaY * 2)) },
      }),
    }).then(() => refreshScreenshot()).catch(error => {
      setStatus(error instanceof Error ? error.message : "Scroll failed", true);
    });
  }, { passive: false });

  setControls(false);
}
