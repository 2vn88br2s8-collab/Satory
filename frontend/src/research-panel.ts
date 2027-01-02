import { escapeHtml } from "./utils";
import { getAccessToken } from "./oidc";

function apiBase(): string {
  const env =
    import.meta.env.VITE_SATORI_API_BASE_URL ??
    import.meta.env.VITE_SATORY_API_BASE_URL ??
    "";
  return env.replace(/\/+$/, "");
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const token = getAccessToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", "Bearer " + token);
  const response = await fetch(apiBase() + path, {
    ...init,
    headers,
    credentials: "include",
    cache: "no-store",
  });
  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json() as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch {
      // keep status-only message
    }
    throw new Error(detail || "Satori API: HTTP " + response.status);
  }
  return response.json() as Promise<T>;
}

export function mountResearchPanel(root: HTMLElement): void {
  root.innerHTML = `
    <section class="research-panel" aria-label="Satori исследования">
      <header class="research-header">
        <h1>Исследования</h1>
        <p class="research-intro">Собирайте доказательства и шаги исследования. Каждый шаг и источник фиксируются с хэшем целостности.</p>
      </header>

      <div class="research-layout">
        <div class="research-card" style="flex: 1;">
          <h2>Создать исследование</h2>
          <form id="research-form" class="research-form">
            <div class="form-row">
              <label>
                Название
                <input type="text" id="research-title" required minlength="1" maxlength="200" />
              </label>
              <label>
                Цель
                <input type="text" id="research-objective" required minlength="1" maxlength="500" />
              </label>
            </div>
            <button type="submit" class="btn btn-primary">Создать исследование</button>
          </form>
          <div id="research-result" style="margin-top: 12px;"></div>
          <h2 style="margin-top: 24px;">Исследования</h2>
          <div id="research-list" class="research-list">Загрузка…</div>
        </div>
      </div>
    </section>
    <style>
      .research-panel { padding: 16px; max-width: 900px; margin: 0 auto; font-family: inherit; }
      .research-header { margin-bottom: 20px; }
      .research-header h1 { font-size: 1.5rem; margin: 0 0 8px 0; }
      .research-intro { color: #6b7280; margin: 0; font-size: 0.9rem; }
      .research-layout { display: flex; gap: 16px; flex-wrap: wrap; }
      .research-card { border: 1px solid #e5e7eb; border-radius: 12px; padding: 16px; background: #ffffff; }
      .research-card h2 { font-size: 1.1rem; margin: 0 0 12px 0; }
      .research-form { display: flex; flex-direction: column; gap: 12px; }
      .research-form label { display: flex; flex-direction: column; gap: 6px; font-size: 0.85rem; color: #374151; }
      .research-form input { padding: 8px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 0.9rem; }
      .research-form button { padding: 10px 16px; font-size: 0.9rem; cursor: pointer; width: fit-content; }
      .btn { padding: 8px 14px; border: 1px solid #d1d5db; border-radius: 6px; background: #ffffff; cursor: pointer; font-size: 0.85rem; }
      .btn:hover { background: #f3f4f6; }
      .btn-primary { background: #4f46e5; color: #fff; border-color: #4f46e5; }
      .btn-primary:hover { background: #4338ca; }
      .research-list { display: flex; flex-direction: column; gap: 10px; margin-top: 16px; }
      .research-item { border: 1px solid #e5e7eb; border-radius: 8px; padding: 12px; background: #f9fafb; }
      .research-item h3 { margin: 0 0 6px 0; font-size: 1rem; }
      .research-item p { margin: 0 0 6px 0; font-size: 0.85rem; color: #6b7280; }
      .research-item .meta { font-size: 0.75rem; color: #9ca3af; }
      .research-empty { color: #9ca3af; font-style: italic; }
      #research-result { padding: 8px; border-radius: 6px; background: #f0f9ff; border: 1px solid #bae6fd; font-size: 0.85rem; color: #1e40af; }
      @media (max-width: 768px) { .research-layout { flex-direction: column; } }
    </style>
  `;

  const form = root.querySelector<HTMLFormElement>("#research-form");
  const list = root.querySelector<HTMLElement>("#research-list");
  const result = root.querySelector<HTMLElement>("#research-result");

  async function loadResearch(): Promise<void> {
    if (!list) return;
    try {
      const data = await requestJson<{ items: Array<{ research_id: string; title: string; objective: string; status: string; created_at: string; created_by_name: string | null }> }>("/api/v1/research");
      list.innerHTML = "";
      if (data.items.length === 0) {
        list.innerHTML = '<p class="research-empty">Исследований нет.</p>';
        return;
      }
      for (const r of data.items) {
        const item = document.createElement("div");
        item.className = "research-item";
        item.innerHTML = `
          <h3>${escapeHtml(r.title)}</h3>
          <p>${escapeHtml(r.objective)}</p>
          <p class="meta">Статус: ${escapeHtml(r.status)} · Создан: ${new Date(r.created_at).toLocaleString()} · Автор: ${escapeHtml(r.created_by_name ?? "—")}</p>
        `;
        list.appendChild(item);
      }
    } catch (error) {
      list.innerHTML = `<p style="color:#ef4444">Ошибка загрузки: ${error instanceof Error ? error.message : String(error)}</p>`;
    }
  }

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!list || !result) return;
    const titleInput = root.querySelector<HTMLInputElement>("#research-title");
    const objectiveInput = root.querySelector<HTMLInputElement>("#research-objective");
    if (!titleInput || !objectiveInput) return;
    try {
      const data = await requestJson<{ research_id: string; status: string }>("/api/v1/research", {
        method: "POST",
        body: JSON.stringify({
          title: titleInput.value.trim(),
          objective: objectiveInput.value.trim(),
          scope: {},
        }),
      });
      result.innerHTML = `<p>Исследование создано: <strong>${escapeHtml(data.research_id)}</strong> (${escapeHtml(data.status)})</p>`;
      form.reset();
      await loadResearch();
    } catch (error) {
      alert("Не удалось создать исследование: " + (error instanceof Error ? error.message : String(error)));
    }
  });

  void loadResearch();
}
