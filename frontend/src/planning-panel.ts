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

export function mountPlanningPanel(root: HTMLElement): void {
  root.innerHTML = `
    <section class="planning-panel" aria-label="Satori планирование">
      <header class="planning-header">
        <h1>Планирование</h1>
        <p class="planning-intro">Сравните варианты действий по критериям. Оценки ставятся человеком — система не ранжирует автономно.</p>
      </header>

      <div class="planning-layout">
        <div class="planning-card" style="flex: 1;">
          <h2>Создать план</h2>
          <form id="planning-form" class="planning-form">
            <div class="form-row">
              <label>
                Название плана
                <input type="text" id="planning-title" required minlength="1" maxlength="200" />
              </label>
              <label>
                Цель
                <input type="text" id="planning-objective" required minlength="1" maxlength="500" />
              </label>
            </div>
            <button type="submit" class="btn btn-primary">Создать план</button>
          </form>
          <div id="planning-result" style="margin-top: 12px;"></div>
          <h2 style="margin-top: 24px;">Планы</h2>
          <div id="plans-list" class="plans-list">Загрузка…</div>
        </div>
      </div>
    </section>
    <style>
      .planning-panel { padding: 16px; max-width: 900px; margin: 0 auto; font-family: inherit; }
      .planning-header { margin-bottom: 20px; }
      .planning-header h1 { font-size: 1.5rem; margin: 0 0 8px 0; }
      .planning-intro { color: #6b7280; margin: 0; font-size: 0.9rem; }
      .planning-layout { display: flex; gap: 16px; flex-wrap: wrap; }
      .planning-card { border: 1px solid #e5e7eb; border-radius: 12px; padding: 16px; background: #ffffff; }
      .planning-card h2 { font-size: 1.1rem; margin: 0 0 12px 0; }
      .planning-form { display: flex; flex-direction: column; gap: 12px; }
      .planning-form label { display: flex; flex-direction: column; gap: 6px; font-size: 0.85rem; color: #374151; }
      .planning-form input { padding: 8px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 0.9rem; }
      .planning-form button { padding: 10px 16px; font-size: 0.9rem; cursor: pointer; width: fit-content; }
      .btn { padding: 8px 14px; border: 1px solid #d1d5db; border-radius: 6px; background: #ffffff; cursor: pointer; font-size: 0.85rem; }
      .btn:hover { background: #f3f4f6; }
      .btn-primary { background: #4f46e5; color: #fff; border-color: #4f46e5; }
      .btn-primary:hover { background: #4338ca; }
      .plans-list { display: flex; flex-direction: column; gap: 10px; margin-top: 16px; }
      .plan-item { border: 1px solid #e5e7eb; border-radius: 8px; padding: 12px; background: #f9fafb; }
      .plan-item h3 { margin: 0 0 6px 0; font-size: 1rem; }
      .plan-item p { margin: 0 0 6px 0; font-size: 0.85rem; color: #6b7280; }
      .plan-empty { color: #9ca3af; font-style: italic; }
      #planning-result { padding: 8px; border-radius: 6px; background: #f0f9ff; border: 1px solid #bae6fd; font-size: 0.85rem; color: #1e40af; }
      @media (max-width: 768px) { .planning-layout { flex-direction: column; } }
    </style>
  `;

  const form = root.querySelector<HTMLFormElement>("#planning-form");
  const list = root.querySelector<HTMLElement>("#plans-list");
  const result = root.querySelector<HTMLElement>("#planning-result");

  async function loadPlans(): Promise<void> {
    if (!list) return;
    try {
      const data = await requestJson<{ items: Array<{ planning_id: string; title: string; objective: string; status: string; created_at: string; requested_by_name: string | null }> }>("/api/v1/planning");
      list.innerHTML = "";
      if (data.items.length === 0) {
        list.innerHTML = '<p class="plan-empty">Планов нет.</p>';
        return;
      }
      for (const p of data.items) {
        const item = document.createElement("div");
        item.className = "plan-item";
        item.innerHTML = `
          <h3>${escapeHtml(p.title)}</h3>
          <p>${escapeHtml(p.objective)}</p>
          <p class="meta">Статус: ${escapeHtml(p.status)} · Создан: ${new Date(p.created_at).toLocaleString()} · Автор: ${escapeHtml(p.requested_by_name ?? "—")}</p>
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
    const titleInput = root.querySelector<HTMLInputElement>("#planning-title");
    const objectiveInput = root.querySelector<HTMLInputElement>("#planning-objective");
    if (!titleInput || !objectiveInput) return;
    try {
      const data = await requestJson<{ planning_id: string; status: string }>("/api/v1/planning", {
        method: "POST",
        body: JSON.stringify({
          title: titleInput.value.trim(),
          objective: objectiveInput.value.trim(),
          scope: {},
          time_horizon: {},
          constraints: [],
        }),
      });
      result.innerHTML = `<p>План создан: <strong>${escapeHtml(data.planning_id)}</strong> (${escapeHtml(data.status)})</p>`;
      form.reset();
      await loadPlans();
    } catch (error) {
      alert("Не удалось создать план: " + (error instanceof Error ? error.message : String(error)));
    }
  });

  void loadPlans();
}
