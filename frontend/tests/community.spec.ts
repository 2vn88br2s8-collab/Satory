import { expect, test } from "@playwright/test";

test("community board loads approved threads and escapes untrusted content", async ({ page }) => {
  await page.route("**/api/v1/community/threads?limit=30", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [{
          id: "thread-1",
          title: "<img src=x onerror=alert(1)>",
          body: "Community body",
          created_at: "2026-12-30T10:00:00Z",
        }],
      }),
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Сообщество" }).click();
  await expect(page.getByRole("heading", { name: "Сообщество" })).toBeVisible();
  await expect(page.locator(".community-post")).toContainText("<img src=x onerror=alert(1)>");
  await expect(page.locator(".community-post img")).toHaveCount(0);
});

test("anonymous thread and feedback submissions use a short-lived guest session", async ({ page }) => {
  const calls: Array<{ path: string; token: string | null; body: string }> = [];
  await page.route("**/api/v1/community/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ token: "opaque-test-guest-token", expires_in: 2592000 }),
    });
  });
  // The browser smoke suite has no API server. Stub the initial feed request
  // separately so it cannot fall through to Vite's unavailable API proxy.
  await page.route("**/api/v1/community/threads?limit=30", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [] }),
    });
  });
  await page.route("**/api/v1/community/threads", async (route) => {
    calls.push({
      path: new URL(route.request().url()).pathname,
      token: route.request().headers()["x-satory-guest-session"] ?? null,
      body: route.request().postData() ?? "",
    });
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({ id: "pending-1", status: "pending" }),
    });
  });
  await page.route("**/api/v1/feedback", async (route) => {
    calls.push({
      path: new URL(route.request().url()).pathname,
      token: route.request().headers()["x-satory-guest-session"] ?? null,
      body: route.request().postData() ?? "",
    });
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({ id: "feedback-1", status: "new" }),
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Сообщество" }).click();
  await page.locator('[data-thread-form] input[name="title"]').fill("Test title");
  await page.locator('[data-thread-form] textarea[name="body"]').fill("Test body");
  await page.locator('[data-thread-form] button[type="submit"]').click();
  await expect(page.locator("[data-community-status]")).toContainText("после модерации");

  await page.getByRole("tab", { name: "Обратная связь" }).click();
  await page.locator('[data-feedback-form] textarea[name="message"]').fill("Feedback text");
  await page.locator('[data-feedback-form] button[type="submit"]').click();
  await expect(page.locator("[data-community-status]")).toContainText("feedback-1");
  expect(calls).toHaveLength(2);
  expect(calls.every((call) => call.token === "opaque-test-guest-token")).toBe(true);
  expect(JSON.parse(calls[0].body)).toEqual({ title: "Test title", body: "Test body" });
  expect(JSON.parse(calls[1].body)).toMatchObject({ category: "bug", message: "Feedback text" });
});

test("moderation tab fails closed for a non-admin identity", async ({ page }) => {
  await page.route("**/api/v1/community/moderation/**", async (route) => {
    await route.fulfill({
      status: 403,
      contentType: "application/json",
      body: JSON.stringify({ detail: "platform administrator required" }),
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Сообщество" }).click();
  await page.getByRole("tab", { name: "Модерация" }).click();
  await expect(page.locator("[data-moderation]")).toContainText("Доступ к очереди модерации закрыт");
  await expect(page.locator("[data-community-status]")).toContainText("вход администратора");
});


test("layer menu groups collapse and search reveals matching layers", async ({ page }) => {
  await page.goto("/");
  const nature = page.getByRole("button", { name: "ПРИРОДНЫЕ ЯВЛЕНИЯ" });
  await nature.click();
  await expect(nature).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator('[data-layer="earthquakes"]')).toBeHidden();

  await page.getByRole("searchbox", { name: "Быстрый поиск" }).fill("землетрясения");
  await expect(nature).toHaveAttribute("aria-expanded", "true");
  await expect(page.locator('[data-layer="earthquakes"]')).toBeVisible();
  await expect(page.locator('[data-layer="weather-alerts"]').locator("xpath=..")).toBeHidden();
});

test("mobile layer drawer opens and closes with Escape", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const toggle = page.getByRole("button", { name: "Слои", exact: true });
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(page.locator(".sidebar")).toHaveClass(/is-open/);
  await page.keyboard.press("Escape");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator(".sidebar")).not.toHaveClass(/is-open/);
});


test("analytics filters observations before calculating standard indicators", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Аналитика" }).click();
  const panel = page.locator("#analytics-panel");
  await expect(panel).toBeVisible();
  await panel.locator("details.analytics-data summary").click();
  await panel.locator('[data-filter="from"]').fill("2025");
  await panel.locator(".analytics-formula").selectOption("mean");
  await panel.locator(".analytics-calculate").click();
  await expect(panel.locator(".analytics-result strong")).toHaveText("111");
  await expect(panel.locator(".analytics-result small")).toContainText("Наблюдений после фильтрации: 2");
});

test("domain formulas calculate density and market concentration", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Аналитика" }).click();
  const panel = page.locator("#analytics-panel");
  await panel.locator(".analytics-family").selectOption("specific");
  await panel.locator(".analytics-formula").selectOption("density");
  await panel.locator('[data-formula-input="population"]').fill("100000");
  await panel.locator('[data-formula-input="area"]').fill("100");
  await panel.locator(".analytics-calculate").click();
  await expect(panel.locator(".analytics-result strong")).toHaveText("1 000");

  await panel.locator(".analytics-formula").selectOption("hhi");
  await panel.locator('[data-formula-input="shares"]').fill("40;35;25");
  await panel.locator(".analytics-calculate").click();
  await expect(panel.locator(".analytics-result strong")).toHaveText("3 450");
});


test("standard moving average uses the last filtered observations", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Аналитика" }).click();
  const panel = page.locator("#analytics-panel");
  await panel.locator(".analytics-formula").selectOption("moving-average");
  await panel.locator('[data-formula-input="window"]').fill("2");
  await panel.locator(".analytics-calculate").click();
  await expect(panel.locator(".analytics-result strong")).toHaveText("111");
});
