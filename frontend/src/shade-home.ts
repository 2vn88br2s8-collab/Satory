import "./style.css";

export function mountShadeLanding(root: HTMLElement): void {
  root.innerHTML = String.raw\`
    <main class="shade-page">
      <div class="shade-stars" aria-hidden="true"></div>
      <section class="shade-hero" aria-labelledby="shade-title">
        <div class="shade-earth" aria-hidden="true">
          <div class="shade-halo"></div>
          <div class="shade-atmosphere"></div>
          <div class="shade-planet">
            <div class="shade-land shade-land-one"></div>
            <div class="shade-land shade-land-two"></div>
            <div class="shade-city-lights"></div>
          </div>
          <div class="shade-horizon"></div>
          <div class="shade-logo-mark"><span></span></div>
        </div>
        <header class="shade-brand">
          <p class="shade-eyebrow">A PRIVATE WINDOW INTO THE DEEP WEB</p>
          <h1 id="shade-title">Satori <span>Shade</span></h1>
          <p class="shade-tagline">Beyond the Event Horizon</p>
        </header>
        <form class="shade-search" id="shade-search" novalidate>
          <label class="shade-sr-only" for="shade-query">Адрес onion-сайта</label>
          <input id="shade-query" name="query" type="text" inputmode="url"
            autocomplete="off" autocapitalize="none" spellcheck="false"
            placeholder="Search onion sites" aria-describedby="shade-help shade-status" />
          <button type="submit">Search <span aria-hidden="true">↗</span></button>
        </form>
        <p class="shade-help" id="shade-help">Введите адрес .onion, чтобы начать.</p>
        <p class="shade-status" id="shade-status" role="status" aria-live="polite">
          <span class="shade-status-dot"></span>
          Demo · Tor connection is not enabled yet
        </p>
      </section>
      <footer class="shade-footer">
        <span>NO ACCOUNT REQUIRED</span>
        <span>PRIVACY BY DEFAULT</span>
        <span>TOR RUNTIME · IN DEVELOPMENT</span>
      </footer>
    </main>\`;

  const form = root.querySelector<HTMLFormElement>("#shade-search");
  const input = root.querySelector<HTMLInputElement>("#shade-query");
  const status = root.querySelector<HTMLParagraphElement>("#shade-status");
  if (!form || !input || !status) return;

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = input.value.trim();
    if (!value) {
      status.textContent = "Введите адрес .onion-сайта.";
      input.focus();
      return;
    }
    const candidate = value.includes("://") ? value : "http://" + value;
    let url: URL;
    try {
      url = new URL(candidate);
    } catch {
      status.textContent = "Проверьте адрес. Нужен корректный v3 .onion URL.";
      input.focus();
      return;
    }
    const hostname = url.hostname.toLowerCase();
    const onion = /^[a-z2-7]{56}\.onion$/.test(hostname);
    if (!onion || (url.protocol !== "http:" && url.protocol !== "https:") ||
        url.username || url.password) {
      status.textContent = "Нужен корректный адрес v3 .onion без данных входа в URL.";
      input.focus();
      return;
    }
    status.textContent = "Адрес принят. Анонимный Tor-браузерный runtime ещё не подключён — переход пока недоступен.";
  });
}
