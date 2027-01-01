import { escapeHtml } from "./utils";
import { getAccessToken } from "./oidc";

type MonitoringRule = {
  rule_id: string;
  name: string;
  description: string;
  query_kind: string;
  query_spec: string;
  schedule_cron: string;
  enabled: boolean;
  last_run_at: string | null;
  next_run_at: string | null;
  created_at: string;
  created_by: string;
  created_by_name: string;
};

type MonitoringAlert = {
  alert_id: string;
  rule_id: string;
  rule_name: string;
  severity: string;
  status: string;
  detected_at: string;
  resolved_at: string | null;
  resolved_by: string | null;
  summary: string;
  evidence_refs: unknown;
};

type ApiBase = { base: string };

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

function renderRules(
  container: HTMLElement,
  rules: MonitoringRule[],
): void {
  container.replaceChildren();
  if (rules.length === 0) {
    const empty = document.createElement("p");
    empty.className = "monitoring-empty";
    empty.textContent =
      "Правил мониторинга нет. Создайте первое правило в панели выше.";
    container.appendChild(empty);
    return;
  }
  for (const rule of rules) {
    const card = document.createElement("article");
    card.className = "monitoring-rule-card";
    card.innerHTML = `
      <div class="monitoring-rule-header">
        <h3 class="monitoring-rule-name">${escapeHtml(rule.name)}</h3>
        <span class="monitoring-rule-kind">${escapeHtml(rule.query_kind)}</span>
        <span class="monitoring-rule-toggle ${rule.enabled ? "on" : "off"}">
          ${rule.enabled ? "ВКЛ" : "ВЫКЛ"}
        </span>
      </div>
      <p class="monitoring-rule-desc">${escapeHtml(rule.description)}</p>
      <div class="monitoring-rule-meta">
        <span>Расписание: ${escapeHtml(rule.schedule_cron)}</span>
        <span>Создан: ${new Date(rule.created_at).toLocaleString()}</span>
        <span>Автор: ${escapeHtml(rule.created_by_name)}</span>
        <span>Последний запуск: ${rule.last_run_at ? new Date(rule.last_run_at).toLocaleString() : "—"}</span>
      </div>
      <div class="monitoring-rule-actions">
        <button type="button" class="btn btn-primary btn-evaluate" data-rule-id="${rule.rule_id}">Оценить сейчас</button>
        <button type="button" class="btn btn-secondary btn-toggle" data-rule-id="${rule.rule_id}">
          ${rule.enabled ? "Отключить" : "Включить"}
        </button>
      </div>
    `;
    container.appendChild(card);
  }
}

function renderAlerts(
  container: HTMLElement,
  alerts: MonitoringAlert[],
): void {
  container.replaceChildren();
  if (alerts.length === 0) {
    const empty = document.createElement("p");
    empty.className = "monitoring-empty";
    empty.textContent = "Алертов нет.";
    container.appendChild(empty);
    return;
  }
  const severityBadge: Record<string, string> = {
    low: "severity-low",
    medium: "severity-medium",
    high: "severity-high",
    critical: "severity-critical",
  };
  for (const alert of alerts) {
    const badgeClass = severityBadge[alert.severity] ?? "severity-low";
    const card = document.createElement("article");
    card.className = "monitoring-alert-card";
    card.innerHTML = `
      <div class="monitoring-alert-header">
        <h3 class="monitoring-alert-summary">${escapeHtml(alert.summary)}</h3>
        <span class="monitoring-alert-badge ${badgeClass}">${escapeHtml(alert.severity)}</span>
        <span class="monitoring-alert-status ${alert.status}">${escapeHtml(alert.status)}</span>
      </div>
      <div class="monitoring-alert-meta">
        <span>Правило: ${escapeHtml(alert.rule_name)}</span>
        <span>Обнаружен: ${new Date(alert.detected_at).toLocaleString()}</span>
        <span>Статус: ${escapeHtml(alert.status)}</span>
      </div>
      <div class="monitoring-alert-actions">
        ${alert.status === "open"
          ? `<button type="button" class="btn btn-danger btn-resolve" data-alert-id="${alert.alert_id}">Разрешить</button>`
          : `<span class="resolved">Разрешён ${new Date(alert.resolved_at!).toLocaleString()}</span>`}
      </div>
    `;
    container.appendChild(card);
  }
}

export function mountMonitoringPanel(root?: HTMLElement): void {
  const container = root ?? document.createElement("div");
  if (!root) document.body.appendChild(container);
  container.innerHTML = `
    <section class="monitoring-panel" aria-label="Satori мониторинг и алерты">
      <header class="monitoring-header">
        <h1>Мониторинг и алерты</h1>
        <p class="monitoring-intro">Пользовательские правила отслеживают изменения и создают алерты на проверку. Система не действует автономно.</p>
      </header>

      <div class="monitoring-section">
        <div class="monitoring-card">
          <h2>Правила мониторинга</h2>
          <form id="monitoring-rule-form" class="monitoring-rule-form">
            <div class="form-row">
              <label>
                Название правила
                <input type="text" id="rule-name" required minlength="1" maxlength="120" />
              </label>
              <label>
                Описание
                <input type="text" id="rule-description" maxlength="500" />
              </label>
            </div>
            <div class="form-row">
              <label>
                Тип запроса
                <select id="rule-kind">
                  <option value="news_volume">Объём новостей</option>
                  <option value="event_count">Количество событий</option>
                  <option value="geo_event">Гео-событие</option>
                  <option value="source_health">Здоровье источника</option>
                </select>
              </label>
              <label>
                Расписание (cron)
                <input type="text" id="rule-cron" value="*/15 * * * *" pattern="^(\\*|[0-9,\\-\\/]+) (\\*|[0-9,\\-\\/]+) (\\*|[0-9,\\-\\/]+) (\\*|[0-9,\\-\\/]+) (\\*|[0-9,\\-\\/]+)$" />
              </label>
            </div>
            <button type="submit" class="btn btn-primary">Создать правило</button>
          </form>
          <div id="monitoring-rules-list" class="monitoring-list"></div>
        </div>
      </div>

      <div class="monitoring-section">
        <div class="monitoring-card">
          <h2>Алерты</h2>
          <div id="monitoring-alerts-list" class="monitoring-list"></div>
          <div class="monitoring-metrics">
            <h3>Метрики (Prometheus)</h3>
            <pre id="monitoring-metrics-body">Загрузка…</pre>
            <button type="button" class="btn btn-secondary btn-refresh-metrics">Обновить метрики</button>
          </div>
        </div>
      </div>
    </section>
    <style>
      .monitoring-panel { padding: 16px; max-width: 1200px; margin: 0 auto; font-family: inherit; }
      .monitoring-header { margin-bottom: 24px; }
      .monitoring-header h1 { font-size: 1.5rem; margin: 0 0 8px 0; }
      .monitoring-intro { color: #6b7280; margin: 0; font-size: 0.9rem; }
      .monitoring-section { display: flex; gap: 16px; flex-wrap: wrap; }
      .monitoring-card { flex: 1 1 420px; border: 1px solid #e5e7eb; border-radius: 12px; padding: 16px; background: #ffffff; }
      .monitoring-card h2 { font-size: 1.1rem; margin: 0 0 12px 0; border-bottom: 1px solid #f3f4f6; padding-bottom: 8px; }
      .monitoring-rule-form { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 16px; }
      .monitoring-rule-form label { display: flex; flex-direction: column; gap: 6px; font-size: 0.85rem; color: #374151; }
      .monitoring-rule-form input, .monitoring-rule-form select { padding: 8px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 0.9rem; }
      .monitoring-rule-form button { grid-column: 1 / -1; padding: 10px 16px; font-size: 0.9rem; cursor: pointer; }
      .monitoring-list { display: flex; flex-direction: column; gap: 12px; }
      .monitoring-rule-card, .monitoring-alert-card { border: 1px solid #e5e7eb; border-radius: 8px; padding: 12px; background: #f9fafb; }
      .monitoring-rule-header, .monitoring-alert-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
      .monitoring-rule-name, .monitoring-alert-summary { margin: 0; font-size: 1rem; }
      .monitoring-rule-kind, .monitoring-alert-badge { font-size: 0.75rem; padding: 2px 8px; border-radius: 10px; color: #fff; }
      .monitoring-rule-kind { background: #4f46e5; }
      .severity-low { background: #10b981; }
      .severity-medium { background: #f59e0b; }
      .severity-high { background: #ef4444; }
      .severity-critical { background: #7f1d1d; }
      .monitoring-alert-status { font-size: 0.75rem; padding: 2px 8px; border-radius: 10px; background: #e5e7eb; color: #374151; }
      .monitoring-alert-status.open { background: #fef3c7; color: #92400e; }
      .monitoring-rule-meta { display: flex; gap: 16px; font-size: 0.8rem; color: #6b7280; margin-bottom: 12px; flex-wrap: wrap; }
      .monitoring-rule-actions, .monitoring-alert-actions { display: flex; gap: 8px; }
      .monitoring-rule-toggle { font-size: 0.75rem; padding: 2px 8px; border-radius: 10px; color: #fff; }
      .monitoring-rule-toggle.on { background: #10b981; }
      .monitoring-rule-toggle.off { background: #9ca3af; }
      .monitoring-empty { color: #9ca3af; font-style: italic; }
      .btn { padding: 8px 14px; border: 1px solid #d1d5db; border-radius: 6px; background: #ffffff; cursor: pointer; font-size: 0.85rem; }
      .btn:hover { background: #f3f4f6; }
      .btn-primary { background: #4f46e5; color: #fff; border-color: #4f46e5; }
      .btn-primary:hover { background: #4338ca; }
      .btn-secondary { background: #f3f4f6; }
      .btn-danger { background: #ef4444; color: #fff; border-color: #ef4444; }
      .btn-danger:hover { background: #dc2626; }
      .monitoring-metrics { margin-top: 16px; }
      .monitoring-metrics h3 { font-size: 0.9rem; margin: 0 0 8px 0; color: #374151; }
      #monitoring-metrics-body { background: #1f2937; color: #10b981; padding: 12px; border-radius: 6px; font-size: 0.75rem; font-family: ui-monospace, SFMono-Regular, monospace; max-height: 300px; overflow: auto; white-space: pre-wrap; }
      .resolved { font-size: 0.8rem; color: #10b981; }
      @media (max-width: 768px) { .monitoring-rule-form { grid-template-columns: 1fr; } }
    </style>
  `;

  const form = root.querySelector<HTMLFormElement>("#monitoring-rule-form");
  const rulesList = root.querySelector<HTMLElement>("#monitoring-rules-list");
  const alertsList = root.querySelector<HTMLElement>("#monitoring-alerts-list");
  const metricsBody = root.querySelector<HTMLElement>("#monitoring-metrics-body");
  const refreshMetrics = root.querySelector<HTMLButtonElement>("#monitoring-metrics-body")?.parentElement?.querySelector<HTMLButtonElement>(".btn-refresh-metrics");

  async function loadRules(): Promise<void> {
    try {
      const data = await requestJson<{ items: MonitoringRule[] }>("/api/v1/monitoring/rules");
      renderRules(rulesList!, data.items);
    } catch (error) {
      rulesList!.innerHTML = `<p class="monitoring-empty" style="color:#ef4444">Ошибка загрузки правил: ${error instanceof Error ? error.message : String(error)}</p>`;
    }
  }

  async function loadAlerts(): Promise<void> {
    try {
      const data = await requestJson<{ items: MonitoringAlert[] }>("/api/v1/monitoring/alerts");
      renderAlerts(alertsList!, data.items);
    } catch (error) {
      alertsList!.innerHTML = `<p class="monitoring-empty" style="color:#ef4444">Ошибка загрузки алертов: ${error instanceof Error ? error.message : String(error)}</p>`;
    }
  }

  async function loadMetrics(): Promise<void> {
    try {
      const data = await requestJson<{ body: string }>("/api/v1/monitoring/metrics");
      metricsBody!.textContent = data.body || "нет метрик";
    } catch (error) {
      metricsBody!.textContent = "Ошибка загрузки метрик: " + (error instanceof Error ? error.message : String(error));
    }
  }

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const nameInput = form.elements.namedItem("rule-name") as HTMLInputElement | undefined ?? document.getElementById("rule-name") as HTMLInputElement;
    const descInput = document.getElementById("rule-description") as HTMLInputElement;
    const kindInput = document.getElementById("rule-kind") as HTMLSelectElement;
    const cronInput = document.getElementById("rule-cron") as HTMLInputElement;
    try {
      await requestJson("/api/v1/monitoring/rules", {
        method: "POST",
        body: JSON.stringify({
          name: nameInput.value.trim(),
          description: descInput.value.trim(),
          query_kind: kindInput.value,
          query_spec: {},
          schedule_cron: cronInput.value.trim() || "*/15 * * * *",
        }),
      });
      form.reset();
      await loadRules();
    } catch (error) {
      alert("Не удалось создать правило: " + (error instanceof Error ? error.message : String(error)));
    }
  });

  rulesList?.addEventListener("click", async (event) => {
    const target = event.target as HTMLButtonElement | null;
    if (!target) return;
    const ruleId = target.dataset.ruleId;
    if (!ruleId) return;
    if (target.classList.contains("btn-evaluate")) {
      try {
        const result = await requestJson(`/api/v1/monitoring/rules/${ruleId}/evaluate`, { method: "POST" });
        alert(`Оценка завершена. Создано алертов: ${result.alerts_created}`);
        await loadRules();
        await loadAlerts();
      } catch (error) {
        alert("Ошибка оценки правила: " + (error instanceof Error ? error.message : String(error)));
      }
    } else if (target.classList.contains("btn-toggle")) {
      try {
        await requestJson(`/api/v1/monitoring/rules/${ruleId}`, { method: "PUT" });
        await loadRules();
      } catch (error) {
        alert("Не удалось изменить правило: " + (error instanceof Error ? error.message : String(error)));
      }
    }
  });

  alertsList?.addEventListener("click", async (event) => {
    const target = event.target as HTMLButtonElement | null;
    if (!target || !target.classList.contains("btn-resolve")) return;
    const alertId = target.dataset.alertId;
    if (!alertId) return;
    if (!confirm("Разрешить этот алерт?")) return;
    try {
      await requestJson(`/api/v1/monitoring/alerts/${alertId}/resolve`, { method: "POST" });
      await loadAlerts();
    } catch (error) {
      alert("Не удалось разрешить алерт: " + (error instanceof Error ? error.message : String(error)));
    }
  });

  refreshMetrics?.addEventListener("click", () => void loadMetrics());

  void loadRules();
  void loadAlerts();
  void loadMetrics();
}
