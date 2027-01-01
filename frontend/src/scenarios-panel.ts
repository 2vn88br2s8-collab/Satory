import { escapeHtml } from "./utils";
import { getAccessToken } from "./oidc";

type Scenario = {
  scenario_id: string;
  question: string;
  scope: unknown;
  status: string;
  created_at: string;
  requested_by_name: string | null;
};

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

export function mountScenariosPanel(root?: HTMLElement): void {
  const container = root ?? document.createElement("div");
  if (!root) document.body.appendChild(container);
  container.innerHTML = `
    <section class="scenarios-panel" aria-label="Satori сценарии">
      <header class="scenarios-header">
        <h1>Сценарии</h1>
        <p class="scenarios-intro">Исследуйте гипотетические сценарии. Система не делает прогнозов автономно — только фиксирует пользовательские допущения.</p>
      </header>

      <div class="scenarios-layout">
        <div class="scenarios-card" style="flex: 1;">
          <h2>Создать сценарий</h2>
          <form id="scenario-form" class="scenario-form">
            <div class="form-row">
              <label>
                Вопрос сценария
                <input type="text" id="scenario-question" required minlength="1" maxlength="500" placeholder="Что произойдёт если…" />
              </label>
            </div>
            <div class="form-row">
              <label>
                Дата начала горизонта
                <input type="date" id="scenario-horizon-start" />
              </label>
              <label>
                Дата конца горизонта
                <input type="date" id="scenario-horizon-end" />
              </label>
            </div>
            <button type="submit" class="btn btn-primary">Создать сценарий</button>
          </form>
          <div id="scenario-result" style="margin-top: 12px;"></div>
          <h2 style="margin-top: 24px;">Список сценариев</h2>
          <div id="scenarios-list" class="scenarios-list">Загрузка…</div>
        </div>
      </div>
    </section>
    <style>
      .scenarios-panel { padding: 16px; max-width: 900px; margin: 0 auto; font-family: inherit; }
      .scenarios-header { margin-bottom: 20px; }
      .scenarios-header h1 { font-size: 1.5rem; margin: 0 0 8px 0; }
      .scenarios-intro { color: #6b7280; margin: 0; font-size: 0.9rem; }
      .scenarios-layout { display: flex; gap: 16px; flex-wrap: wrap; }
      .scenarios-card { border: 1px solid #e5e7eb; border-radius: 12px; padding: 16px; background: #ffffff; }
      .scenarios-card h2 { font-size: 1.1rem; margin: 0 0 12px 0; }
      .scenario-form { display: flex; flex-direction: column; gap: 12px; }
      .scenario-form label { display: flex; flex-direction: column; gap: 6px; font-size: 0.85rem; color: #374151; }
      .scenario-form input { padding: 8px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 0.9rem; }
      .scenario-form button { padding: 10px 16px; font-size: 0.9rem; cursor: pointer; width: fit-content; }
      .btn { padding: 8px 14px; border: 1px solid #d1d5db; border-radius: 6px; background: #ffffff; cursor: pointer; font-size: 0.85rem; }
      .btn:hover { background: #f3f4f6; }
      .btn-primary { background: #4f46e5; color: #fff; border-color: #4f46e5; }
      .btn-primary:hover { background: #4338ca; }
      .scenarios-list { display: flex; flex-direction: column; gap: 10px; margin-top: 16px; }
      .scenario-item { border: 1px solid #e5e7eb; border-radius: 8px; padding: 12px; background: #f9fafb; }
      .scenario-item h3 { margin: 0 0 6px 0; font-size: 1rem; }
      .scenario-item p { margin: 0 0 6px 0; font-size: 0.85rem; color: #6b7280; }
      .scenario-item .meta { font-size: 0.75rem; color: #9ca3af; }
      .scenario-empty { color: #9ca3af; font-style: italic; }
      #scenario-result { padding: 8px; border-radius: 6px; background: #f0f9ff; border: 1px solid #bae6fd; font-size: 0.85rem; color: #1e40af; }
      @media (max-width: 768px) { .scenarios-layout { flex-direction: column; } }
    </style>
  `;

  const form = root.querySelector<HTMLFormElement>("#scenario-form");
  const list = root.querySelector<HTMLElement>("#scenarios-list");
  const result = root.querySelector<HTMLElement>("#scenario-result");

  async function loadScenarios(): Promise<void> {
    try {
      const data = await requestJson<{ items: Scenario[] }>("/api/v1/scenarios");
      list!.innerHTML = "";
      if (data.items.length === 0) {
        list!.innerHTML = '<p class="scenario-empty">Сценариев нет.</p>';
        return;
      }
      for (const s of data.items) {
        const item = document.createElement("div");
        item.className = "scenario-item";
        item.innerHTML = `
          <h3>${escapeHtml(s.question)}</h3>
          <p>Статус: <strong>${escapeHtml(s.status)}</strong> · Создан: ${new Date(s.created_at).toLocaleString()}</p>
          <p class="meta">Автор: ${escapeHtml(s.requested_by_name ?? "—")}</p>
        `;
        list!.appendChild(item);
      }
    } catch (error) {
      list!.innerHTML = `<p style="color:#ef4444">Ошибка загрузки: ${error instanceof Error ? error.message : String(error)}</p>`;
    }
  }

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const questionInput = document.getElementById("scenario-question") as HTMLInputElement;
    const startInput = document.getElementById("scenario-horizon-start") as HTMLInputElement;
    const endInput = document.getElementById("scenario-horizon-end") as HTMLInputElement;
    try {
      const data = await requestJson<{ scenario_id: string; status: string }>("/api/v1/scenarios", {
        method: "POST",
        body: JSON.stringify({
          question: questionInput.value.trim(),
          scope: {},
          horizon_start: startInput.value || null,
          horizon_end: endInput.value || null,
        }),
      });
      result!.innerHTML = `<p>Сценарий создан: <strong>${escapeHtml(data.scenario_id)}</strong> (${escapeHtml(data.status)})</p>`;
      form.reset();
      await loadScenarios();
    } catch (error) {
      alert("Не удалось создать сценарий: " + (error instanceof Error ? error.message : String(error)));
    }
  });

  void loadScenarios();
}
