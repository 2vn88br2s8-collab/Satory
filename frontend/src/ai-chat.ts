import { escapeHtml } from "./utils";
import { getAccessToken } from "./oidc";

type AIMessage = {
  role: "user" | "assistant" | "system";
  content: string;
};

type AIProvider = {
  provider_id: string;
  enabled: boolean;
  requires_credentials: boolean;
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

export function mountAIChatPanel(root: HTMLElement): void {
  root.innerHTML = `
    <section class="ai-chat-panel" aria-label="Satori AI чат">
      <header class="ai-chat-header">
        <h1>AI чат</h1>
        <p class="ai-chat-intro">Задайте вопрос модели. Сообщения отправляются только по вашему действийу. Система не пишет сама.</p>
      </header>

      <div class="ai-chat-layout">
        <aside class="ai-chat-sidebar" style="flex: 0 0 260px; border-right: 1px solid #e5e7eb; padding: 16px;">
          <h2 style="font-size: 1rem; margin: 0 0 12px 0;">Провайдеры</h2>
          <div id="ai-providers-list" class="ai-providers-list">Загрузка…</div>
          <div style="margin-top: 16px;">
            <p style="font-size: 0.8rem; color: #6b7280; margin: 0 0 8px 0;">Ключи API хранятся зашифрованно. Добавьте их в настройках профиля.</p>
          </div>
        </aside>

        <main class="ai-chat-main" style="flex: 1;">
          <div id="ai-chat-messages" class="ai-chat-messages" style="height: 420px; overflow-y: auto; border: 1px solid #e5e7eb; border-radius: 8px; padding: 16px; background: #ffffff; margin-bottom: 12px;">
            <div class="ai-chat-empty">Напишите первое сообщение.</div>
          </div>
          <form id="ai-chat-form" class="ai-chat-form" style="display: flex; gap: 8px;">
            <select id="ai-provider-select" style="flex: 0 0 160px; padding: 10px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 0.9rem;">
              <option value="">Авто</option>
            </select>
            <input type="text" id="ai-message-input" placeholder="Ваше сообщение…" style="flex: 1; padding: 10px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 0.9rem;" />
            <button type="submit" class="btn btn-primary" id="ai-send">Отправить</button>
          </form>
          <p id="ai-chat-status" style="font-size: 0.8rem; color: #6b7280; margin: 0;"></p>
        </main>
      </div>
    </section>
    <style>
      .ai-chat-panel { padding: 16px; max-width: 1000px; margin: 0 auto; font-family: inherit; }
      .ai-chat-header { margin-bottom: 20px; }
      .ai-chat-header h1 { font-size: 1.5rem; margin: 0 0 8px 0; }
      .ai-chat-intro { color: #6b7280; margin: 0; font-size: 0.9rem; }
      .ai-chat-layout { display: flex; gap: 16px; }
      .ai-providers-list { display: flex; flex-direction: column; gap: 8px; }
      .ai-provider-item { padding: 10px 12px; border: 1px solid #e5e7eb; border-radius: 6px; background: #f9fafb; font-size: 0.85rem; }
      .ai-provider-item.enabled { border-left: 3px solid #10b981; }
      .ai-provider-item.disabled { border-left: 3px solid #9ca3af; opacity: 0.7; }
      .ai-chat-messages { display: flex; flex-direction: column; gap: 12px; }
      .ai-message { display: flex; gap: 12px; padding: 12px; border-radius: 8px; }
      .ai-message.user { background: #eff6ff; }
      .ai-message.assistant { background: #f9fafb; }
      .ai-message-bubble { max-width: 70%; padding: 10px 14px; border-radius: 10px; white-space: pre-wrap; }
      .ai-message.user .ai-message-bubble { background: #dbeafe; }
      .ai-message.assistant .ai-message-bubble { background: #ffffff; border: 1px solid #e5e7eb; }
      .ai-message-meta { font-size: 0.75rem; color: #6b7280; margin-top: 4px; }
      .ai-chat-empty { color: #9ca3af; font-style: italic; text-align: center; padding: 40px 0; }
      .btn { padding: 8px 14px; border: 1px solid #d1d5db; border-radius: 6px; background: #ffffff; cursor: pointer; font-size: 0.85rem; }
      .btn:hover { background: #f3f4f6; }
      .btn-primary { background: #4f46e5; color: #fff; border-color: #4f46e5; }
      .btn-primary:hover { background: #4338ca; }
      .btn-primary:disabled { opacity: 0.6; cursor: not-allowed; }
      #ai-chat-status { min-height: 1.2em; }
      @media (max-width: 768px) { .ai-chat-layout { flex-direction: column; } .ai-chat-sidebar { flex: 1; border-right: none; border-bottom: 1px solid #e5e7eb; padding-bottom: 0; margin-bottom: 16px; } }
    </style>
  `;

  const providersList = root.querySelector<HTMLElement>("#ai-providers-list");
  const providerSelect = root.querySelector<HTMLSelectElement>("#ai-provider-select");
  const messagesContainer = root.querySelector<HTMLElement>("#ai-chat-messages");
  const form = root.querySelector<HTMLFormElement>("#ai-chat-form");
  const input = root.querySelector<HTMLInputElement>("#ai-message-input");
  const sendButton = root.querySelector<HTMLButtonElement>("#ai-send");
  const statusEl = root.querySelector<HTMLElement>("#ai-chat-status");

  async function loadProviders(): Promise<void> {
    if (!providersList || !providerSelect) return;
    try {
      const data = await requestJson<{ providers: AIProvider[]; zero_cost: boolean }>("/api/v1/ai/providers");
      providersList.innerHTML = "";
      providerSelect.innerHTML = '<option value="">Авто</option>';
      for (const p of data.providers) {
        const item = document.createElement("div");
        item.className = "ai-provider-item " + (p.enabled ? "enabled" : "disabled");
        item.innerHTML = `<strong>${escapeHtml(p.provider_id)}</strong><br><span style="font-size:0.75rem;color:#6b7280">${p.requires_credentials ? "требуется ключ API" : "без ключа"} · ${p.enabled ? "включён" : "выключен"}</span>`;
        providersList.appendChild(item);
        const option = document.createElement("option");
        option.value = p.provider_id;
        option.textContent = p.provider_id;
        providerSelect.appendChild(option);
      }
    } catch (error) {
      if (providersList) {
        providersList.innerHTML = `<p style="color:#ef4444">Ошибка: ${error instanceof Error ? error.message : String(error)}</p>`;
      }
    }
  }

  function addMessage(role: AIMessage["role"], content: string): void {
    if (!messagesContainer) return;
    const bubble = document.createElement("div");
    bubble.className = `ai-message ${role}`;
    bubble.innerHTML = `
      <div class="ai-message-bubble">${escapeHtml(content)}</div>
      <div class="ai-message-meta">${role === "user" ? "Вы" : "Ассистент"} · ${new Date().toLocaleTimeString()}</div>
    `;
    messagesContainer.appendChild(bubble);
    messagesContainer.scrollTop = messagesContainer.scrollHeight;
  }

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!input || !sendButton || !statusEl || !messagesContainer || !form) return;
    const message = input.value.trim();
    if (!message) return;
    input.disabled = true;
    sendButton.disabled = true;
    statusEl.textContent = "Отправка…";
    addMessage("user", message);
    messagesContainer.innerHTML = messagesContainer.innerHTML.replace(
      '<div class="ai-chat-empty">Напишите первое сообщение.</div>',
      "",
    );
    try {
      const payload: { provider_id: string; messages: AIMessage[] } = {
        provider_id: providerSelect?.value || "",
        messages: [
          { role: "user", content: message },
        ],
      };
      const data = await requestJson<{ role: string; content: string; provider_id: string; model: string; usage: { prompt_tokens: number; completion_tokens: number; total_tokens: number } }>("/api/v1/ai/chat", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      addMessage("assistant", data.content);
      statusEl.textContent = `Модель: ${data.provider_id} / ${data.model} · токены: ${data.usage.total_tokens}`;
    } catch (error) {
      statusEl.textContent = "Ошибка: " + (error instanceof Error ? error.message : String(error));
      statusEl.style.color = "#ef4444";
    } finally {
      input.disabled = false;
      sendButton.disabled = false;
      input.value = "";
      input.focus();
    }
  });

  void loadProviders();
}
