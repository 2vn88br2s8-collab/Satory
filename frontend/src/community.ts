import { getAccessToken } from "./oidc";

type Thread = { id: string; title: string; body: string; created_at: string };
type Comment = { id: string; body: string; created_at: string };
type Feed = { items: Thread[] };
type QueuePost = {
  id: string; post_type: "thread" | "comment"; parent_post_id: string | null;
  title: string | null; body: string; moderation_status: string; created_at: string;
};
type QueueReport = {
  id: string; post_id: string; reason: string; details: string | null;
  status: string; post_title: string | null; created_at: string;
};
type QueueFeedback = {
  id: string; category: string; message: string; page_path: string | null;
  status: string; created_at: string;
};

let guestToken: string | null = null;
let activeThread: string | null = null;
let panel: HTMLElement | null = null;

async function api<T>(path: string, init: RequestInit = {}, admin = false): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  if (admin) {
    const token = getAccessToken();
    if (!token) throw new Error("Для модерации требуется вход администратора.");
    headers.set("Authorization", "Bearer " + token);
  } else if (guestToken && path !== "/api/v1/community/session") {
    headers.set("X-Satory-Guest-Session", guestToken);
  }
  const response = await fetch(path, { ...init, headers, credentials: "omit" });
  if (!response.ok) {
    let detail = "HTTP " + response.status;
    try {
      const payload = await response.json() as { detail?: string };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch { /* keep the HTTP status */ }
    throw new Error(detail);
  }
  return await response.json() as T;
}

function escapeHtml(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character] ?? character);
}
function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString();
}
function showMessage(message: string, error = false): void {
  const node = panel?.querySelector<HTMLElement>("[data-community-status]");
  if (node) {
    node.textContent = message;
    node.dataset.state = error ? "error" : "info";
  }
}
function requirePanel(): HTMLElement {
  if (!panel) throw new Error("Панель сообщества ещё не создана.");
  return panel;
}
async function ensureGuestSession(): Promise<void> {
  if (guestToken) return;
  const result = await api<{ token: string }>("/api/v1/community/session", { method: "POST" });
  if (!result.token) throw new Error("Сервер не выдал анонимную сессию.");
  guestToken = result.token;
}

async function loadFeed(): Promise<void> {
  const root = requirePanel().querySelector<HTMLElement>("[data-feed]");
  if (!root) return;
  root.innerHTML = '<p class="community-muted">Загружаем публикации…</p>';
  try {
    const feed = await api<Feed>("/api/v1/community/threads?limit=30");
    root.innerHTML = feed.items.length ? feed.items.map((thread) => `
      <article class="community-post" data-thread="${escapeHtml(thread.id)}">
        <div class="community-post-meta"><span>АНОНИМНО</span><time>${escapeHtml(formatDate(thread.created_at))}</time></div>
        <h3>${escapeHtml(thread.title)}</h3>
        <p>${escapeHtml(thread.body)}</p>
        <div class="community-post-actions">
          <button type="button" data-open-thread="${escapeHtml(thread.id)}">Комментарии</button>
          <button type="button" data-report-thread="${escapeHtml(thread.id)}">Пожаловаться</button>
        </div>
      </article>`).join("") : '<p class="community-muted">Пока нет опубликованных тем. Новые публикации появляются после проверки модератором.</p>';
  } catch (error) {
    root.innerHTML = '<p class="community-muted">Не удалось загрузить ленту.</p>';
    showMessage(error instanceof Error ? error.message : "Ошибка загрузки", true);
  }
}
async function openThread(threadId: string): Promise<void> {
  activeThread = threadId;
  const root = requirePanel().querySelector<HTMLElement>("[data-thread-detail]");
  if (!root) return;
  root.hidden = false;
  root.innerHTML = '<h3>Комментарии</h3><p class="community-muted">Загружаем…</p>';
  try {
    const result = await api<{ items: Comment[] }>(
      "/api/v1/community/threads/" + encodeURIComponent(threadId) + "/comments",
    );
    root.innerHTML = `<h3>Комментарии</h3>` +
      (result.items.length ? result.items.map((comment) => `
        <p class="community-comment"><span>АНОНИМ · ${escapeHtml(formatDate(comment.created_at))}</span>${escapeHtml(comment.body)}</p>`).join("") : '<p class="community-muted">Комментариев пока нет.</p>') +
      `<form data-comment-form><label>Ваш комментарий<textarea name="body" maxlength="8000" required></textarea></label><button type="submit">Отправить на проверку</button></form>`;
    root.querySelector<HTMLFormElement>("[data-comment-form]")?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget as HTMLFormElement;
      const body = new FormData(form).get("body");
      if (typeof body !== "string" || !body.trim()) return;
      try {
        await ensureGuestSession();
        await api("/api/v1/community/comments", {
          method: "POST", body: JSON.stringify({ parent_post_id: threadId, body }),
        });
        form.reset();
        showMessage("Комментарий отправлен и ожидает модерации.");
      } catch (error) {
        showMessage(error instanceof Error ? error.message : "Ошибка отправки", true);
      }
    });
  } catch (error) {
    root.innerHTML = '<p class="community-muted">Не удалось загрузить комментарии.</p>';
    showMessage(error instanceof Error ? error.message : "Ошибка", true);
  }
}

async function reportThread(threadId: string): Promise<void> {
  const reason = window.prompt("Причина жалобы: spam, harassment, illegal, privacy или other", "spam");
  if (!reason) return;
  if (!["spam", "harassment", "illegal", "privacy", "other"].includes(reason)) {
    showMessage("Неизвестная причина жалобы.", true); return;
  }
  const details = window.prompt("Дополнительные сведения (необязательно)", "") ?? "";
  try {
    await ensureGuestSession();
    await api("/api/v1/community/threads/" + encodeURIComponent(threadId) + "/reports", {
      method: "POST", body: JSON.stringify({ reason, details }),
    });
    showMessage("Жалоба отправлена модераторам.");
  } catch (error) {
    showMessage(error instanceof Error ? error.message : "Ошибка отправки", true);
  }
}

async function submitThread(form: HTMLFormElement): Promise<void> {
  const data = new FormData(form);
  const title = data.get("title"), body = data.get("body");
  if (typeof title !== "string" || typeof body !== "string") return;
  try {
    await ensureGuestSession();
    await api("/api/v1/community/threads", {
      method: "POST", body: JSON.stringify({ title, body }),
    });
    form.reset();
    showMessage("Публикация отправлена. Она появится в ленте после модерации.");
  } catch (error) {
    showMessage(error instanceof Error ? error.message : "Ошибка отправки", true);
  }
}

async function submitFeedback(form: HTMLFormElement): Promise<void> {
  const data = new FormData(form);
  const category = data.get("category"), message = data.get("message");
  if (typeof category !== "string" || typeof message !== "string") return;
  try {
    await ensureGuestSession();
    const result = await api<{ id: string; status: string }>("/api/v1/feedback", {
      method: "POST",
      body: JSON.stringify({ category, message, page_path: window.location.pathname }),
    });
    form.reset();
    showMessage("Отзыв принят. Номер обращения: " + result.id);
  } catch (error) {
    showMessage(error instanceof Error ? error.message : "Ошибка отправки", true);
  }
}

async function loadModeration(): Promise<void> {
  const root = requirePanel().querySelector<HTMLElement>("[data-moderation]");
  if (!root) return;
  root.hidden = false;
  root.innerHTML = '<p class="community-muted">Проверяем права модератора…</p>';
  try {
    const [posts, reports, feedback] = await Promise.all([
      api<{ items: QueuePost[] }>("/api/v1/community/moderation/posts", {}, true),
      api<{ items: QueueReport[] }>("/api/v1/community/moderation/reports", {}, true),
      api<{ items: QueueFeedback[] }>("/api/v1/community/moderation/feedback", {}, true),
    ]);
    root.innerHTML = `
      <div class="community-section-head"><h3>Публикации и комментарии</h3><button type="button" data-refresh-moderation>Обновить</button></div>
      ${posts.items.length ? posts.items.map((item) => `
        <article class="community-queue-item"><small>${escapeHtml(item.post_type)} · ${escapeHtml(item.moderation_status)}</small>
          <b>${escapeHtml(item.title || "Комментарий")}</b><p>${escapeHtml(item.body)}</p>
          <div><button data-post-action="approve" data-id="${escapeHtml(item.id)}">Одобрить</button>
          <button data-post-action="hide" data-id="${escapeHtml(item.id)}">Скрыть</button>
          <button data-post-action="remove" data-id="${escapeHtml(item.id)}">Удалить</button></div>
        </article>`).join("") : '<p class="community-muted">Нет публикаций в очереди.</p>'}
      <h3>Жалобы (${reports.items.length})</h3>
      ${reports.items.map((item) => `
        <article class="community-queue-item"><small>${escapeHtml(item.reason)} · ${escapeHtml(item.status)}</small>
          <b>${escapeHtml(item.post_title || item.post_id)}</b><p>${escapeHtml(item.details || "")}</p>
          <button data-report-action="mark_reviewing" data-id="${escapeHtml(item.id)}">В работу</button>
          <button data-report-action="resolve" data-id="${escapeHtml(item.id)}">Решено</button>
          <button data-report-action="dismiss" data-id="${escapeHtml(item.id)}">Отклонить</button>
        </article>`).join("")}
      <h3>Обратная связь (${feedback.items.length})</h3>
      ${feedback.items.map((item) => `
        <article class="community-queue-item"><small>${escapeHtml(item.category)} · ${escapeHtml(item.status)}</small>
          <p>${escapeHtml(item.message)}</p>
          <button data-feedback-action="mark_reviewing" data-id="${escapeHtml(item.id)}">В работу</button>
          <button data-feedback-action="resolve" data-id="${escapeHtml(item.id)}">Решено</button>
          <button data-feedback-action="close" data-id="${escapeHtml(item.id)}">Закрыть</button>
        </article>`).join("")}
    `;
    root.querySelector("[data-refresh-moderation]")?.addEventListener("click", () => void loadModeration());
    root.querySelectorAll<HTMLButtonElement>("[data-post-action]").forEach((button) => {
      button.addEventListener("click", () => void moderate("/api/v1/community/moderation/posts/" + button.dataset.id, button.dataset.postAction!));
    });
    root.querySelectorAll<HTMLButtonElement>("[data-report-action]").forEach((button) => {
      button.addEventListener("click", () => void moderate("/api/v1/community/moderation/reports/" + button.dataset.id, button.dataset.reportAction!));
    });
    root.querySelectorAll<HTMLButtonElement>("[data-feedback-action]").forEach((button) => {
      button.addEventListener("click", () => void moderate("/api/v1/community/moderation/feedback/" + button.dataset.id, button.dataset.feedbackAction!));
    });
  } catch (error) {
    root.innerHTML = '<p class="community-muted">Доступ к очереди модерации закрыт или API недоступен.</p>';
    showMessage(error instanceof Error ? error.message : "Ошибка доступа", true);
  }
}
async function moderate(path: string, action: string): Promise<void> {
  const reason = window.prompt("Причина действия (необязательно)", "") ?? "";
  try {
    await api(path, { method: "POST", body: JSON.stringify({ action, reason }) }, true);
    showMessage("Действие модерации записано в журнал.");
    await loadModeration();
    await loadFeed();
  } catch (error) {
    showMessage(error instanceof Error ? error.message : "Ошибка модерации", true);
  }
}

export function mountCommunityPanel(): void {
  const header = document.querySelector<HTMLElement>(".topbar");
  if (!header || panel) return;
  const trigger = document.createElement("button");
  trigger.className = "community-trigger";
  trigger.type = "button";
  trigger.textContent = "Сообщество";
  trigger.setAttribute("aria-expanded", "false");
  header.insertBefore(trigger, header.querySelector("#sign-in"));

  panel = document.createElement("section");
  panel.className = "community-panel";
  panel.hidden = true;
  panel.setAttribute("aria-label", "Сообщество Satory");
  panel.innerHTML = `
    <header class="community-header"><div><span class="community-kicker">SATORY / COMMUNITY</span><h2>Сообщество</h2></div>
      <button type="button" class="community-close" aria-label="Закрыть">×</button></header>
    <div class="community-tabs" role="tablist">
      <button type="button" role="tab" aria-selected="true" data-tab="board">Обсуждения</button>
      <button type="button" role="tab" aria-selected="false" data-tab="feedback">Обратная связь</button>
      <button type="button" role="tab" aria-selected="false" data-tab="moderation">Модерация</button>
    </div>
    <div class="community-status" data-community-status role="status" aria-live="polite">Публикации проходят предварительную модерацию. Вложения пока отключены.</div>
    <section data-view="board">
      <form class="community-form" data-thread-form><h3>Новая публикация</h3>
        <label>Заголовок<input name="title" maxlength="180" required /></label>
        <label>Текст<textarea name="body" maxlength="8000" required></textarea></label>
        <button type="submit">Отправить на проверку</button>
      </form>
      <div data-feed aria-live="polite"></div><div data-thread-detail hidden></div>
    </section>
    <section data-view="feedback" hidden>
      <form class="community-form" data-feedback-form><h3>Отправить отзыв</h3>
        <label>Тип<select name="category"><option value="bug">Ошибка</option><option value="idea">Идея</option><option value="general">Общее</option></select></label>
        <label>Сообщение<textarea name="message" maxlength="8000" required></textarea></label>
        <button type="submit">Отправить отзыв</button>
      </form>
      <p class="community-muted">Отзыв доступен только команде Satory. Контактные данные не требуются.</p>
    </section>
    <section data-view="moderation" hidden><div data-moderation hidden></div></section>`;
  document.querySelector(".shell")?.append(panel);
  trigger.addEventListener("click", () => {
    const open = panel?.hidden ?? true;
    if (!panel) return;
    panel.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
    if (open) void loadFeed();
  });
  panel.querySelector(".community-close")?.addEventListener("click", () => {
    if (!panel) return;
    panel.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
  });
  panel.querySelectorAll<HTMLButtonElement>("[data-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      panel?.querySelectorAll<HTMLElement>("[data-view]").forEach((view) => {
        view.hidden = view.dataset.view !== button.dataset.tab;
      });
      panel?.querySelectorAll<HTMLButtonElement>("[data-tab]").forEach((tab) =>
        tab.setAttribute("aria-selected", String(tab === button)));
      if (button.dataset.tab === "moderation") void loadModeration();
    });
  });
  panel.querySelector<HTMLFormElement>("[data-thread-form]")?.addEventListener("submit", (event) => {
    event.preventDefault(); void submitThread(event.currentTarget as HTMLFormElement);
  });
  panel.querySelector<HTMLFormElement>("[data-feedback-form]")?.addEventListener("submit", (event) => {
    event.preventDefault(); void submitFeedback(event.currentTarget as HTMLFormElement);
  });
  panel.addEventListener("click", (event) => {
    const target = event.target as HTMLElement;
    const openButton = target.closest<HTMLButtonElement>("[data-open-thread]");
    if (openButton?.dataset.openThread) void openThread(openButton.dataset.openThread);
    const reportButton = target.closest<HTMLButtonElement>("[data-report-thread]");
    if (reportButton?.dataset.reportThread) void reportThread(reportButton.dataset.reportThread);
  });
}
