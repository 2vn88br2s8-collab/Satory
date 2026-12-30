type LayerCheckbox = HTMLInputElement & { dataset: DOMStringMap };

export function mountMenuUX(): void {
  const sidebar = document.querySelector<HTMLElement>(".sidebar");
  const header = document.querySelector<HTMLElement>(".topbar");
  const intro = sidebar?.querySelector<HTMLElement>(".intro");
  if (!sidebar || !header || !intro || sidebar.dataset.menuEnhanced === "true") return;
  sidebar.dataset.menuEnhanced = "true";

  const toolbar = document.createElement("section");
  toolbar.className = "menu-tools";
  toolbar.setAttribute("aria-label", "Поиск и фильтр слоёв");
  toolbar.innerHTML = `
    <label class="menu-search-label" for="layer-search">Быстрый поиск</label>
    <input id="layer-search" class="menu-search" type="search" placeholder="Например, землетрясения" autocomplete="off" />
    <div class="menu-tool-row">
      <button type="button" class="menu-filter" aria-pressed="false">Только включённые</button>
      <span class="menu-count" role="status" aria-live="polite">Выбрано: 0</span>
    </div>
    <p class="menu-hint">Выберите слой, чтобы показать данные на глобусе.</p>
    <p class="menu-empty" hidden>Ничего не найдено. Измените запрос или фильтр.</p>`;
  intro.insertAdjacentElement("afterend", toolbar);

  const groups = Array.from(sidebar.querySelectorAll<HTMLElement>(".section-title"));
  groups.forEach((heading, index) => {
    const button = document.createElement("button");
    const panel = document.createElement("div");
    const panelId = "menu-group-" + (index + 1);
    button.type = "button";
    button.className = "section-title menu-group-toggle";
    button.textContent = heading.textContent?.trim() ?? "Категория";
    button.setAttribute("aria-expanded", "true");
    button.setAttribute("aria-controls", panelId);
    panel.className = "menu-group-content";
    panel.id = panelId;
    heading.replaceWith(button);
    button.insertAdjacentElement("afterend", panel);
    let sibling = panel.nextElementSibling;
    while (sibling && !sibling.classList.contains("section-title") && !sibling.classList.contains("sidebar-foot")) {
      const next = sibling.nextElementSibling;
      panel.append(sibling);
      sibling = next;
    }
    button.addEventListener("click", () => {
      const expanded = button.getAttribute("aria-expanded") === "true";
      button.setAttribute("aria-expanded", String(!expanded));
      panel.hidden = expanded;
    });
  });

  const search = toolbar.querySelector<HTMLInputElement>("#layer-search")!;
  const activeOnly = toolbar.querySelector<HTMLButtonElement>(".menu-filter")!;
  const count = toolbar.querySelector<HTMLElement>(".menu-count")!;
  const empty = toolbar.querySelector<HTMLElement>(".menu-empty")!;
  let filterActive = false;

  const update = (): void => {
    const query = search.value.trim().toLocaleLowerCase();
    let visibleGroups = 0;
    let visibleItems = 0;
    let selected = 0;
    sidebar.querySelectorAll<HTMLInputElement>("[data-layer]").forEach((input) => {
      if (input.checked) selected += 1;
    });
    count.textContent = "Включено: " + selected;
    sidebar.querySelectorAll<HTMLElement>(".menu-group-content").forEach((group) => {
      let groupVisible = 0;
      Array.from(group.children).forEach((child) => {
        if (!(child instanceof HTMLElement)) return;
        if (!child.matches(".layer-row, .catalog-row")) return;
        const matchesText = !query || (child.textContent ?? "").toLocaleLowerCase().includes(query);
        const checkbox = child.querySelector<HTMLInputElement>("[data-layer]");
        const matchesState = !filterActive || Boolean(checkbox?.checked);
        const visible = matchesText && matchesState;
        child.hidden = !visible;
        if (visible) { groupVisible += 1; visibleItems += 1; }
      });
      const heading = group.previousElementSibling as HTMLButtonElement | null;
      const visible = groupVisible > 0;
      group.hidden = !visible || heading?.getAttribute("aria-expanded") !== "true";
      if (heading) heading.hidden = !visible;
      if (visible) visibleGroups += 1;
    });
    empty.hidden = visibleItems > 0 || (!query && !filterActive);
  };

  search.addEventListener("input", update);
  activeOnly.addEventListener("click", () => {
    filterActive = !filterActive;
    activeOnly.setAttribute("aria-pressed", String(filterActive));
    activeOnly.textContent = filterActive ? "Показать все слои" : "Только включённые";
    update();
  });
  sidebar.querySelectorAll<HTMLInputElement>("[data-layer]").forEach((input) => {
    input.addEventListener("change", update);
  });
  update();

  const mobileToggle = document.createElement("button");
  mobileToggle.type = "button";
  mobileToggle.className = "menu-mobile-toggle";
  mobileToggle.textContent = "Слои";
  mobileToggle.setAttribute("aria-controls", "satory-sidebar");
  mobileToggle.setAttribute("aria-expanded", "false");
  sidebar.id = "satory-sidebar";
  header.insertBefore(mobileToggle, header.querySelector(".community-trigger, #sign-in"));
  const closeMobile = (): void => {
    sidebar.classList.remove("is-open");
    mobileToggle.setAttribute("aria-expanded", "false");
  };
  mobileToggle.addEventListener("click", () => {
    const open = !sidebar.classList.contains("is-open");
    sidebar.classList.toggle("is-open", open);
    mobileToggle.setAttribute("aria-expanded", String(open));
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeMobile();
  });
  document.addEventListener("click", (event) => {
    if (!sidebar.classList.contains("is-open")) return;
    const target = event.target;
    if (target instanceof Node && !sidebar.contains(target) && !mobileToggle.contains(target)) closeMobile();
  });
}
