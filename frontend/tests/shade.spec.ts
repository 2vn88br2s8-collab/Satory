import { expect, test } from "@playwright/test";

test("Shade rejects clearnet navigation before creating a session", async ({ page }) => {
  let apiCalls = 0;
  await page.route("**/api/v1/shade/**", async route => {
    apiCalls += 1;
    await route.fulfill({ status: 500, body: "unexpected API call" });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/shade");
  await expect(page.getByRole("heading", { name: /Beyond the event horizon/i })).toBeVisible();
  await page.locator("#shade-url").fill("https://example.com");
  await page.locator("#shade-url").press("Enter");
  await expect(page.locator("#shade-status")).toContainText("Нужен корректный v3 .onion");
  expect(apiCalls).toBe(0);
});

test("Shade creates an isolated session and renders the remote browser viewport", async ({ page }) => {
  const calls: string[] = [];
  await page.route("**/api/v1/shade/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    calls.push(request.method() + " " + path);
    if (path === "/api/v1/shade/session" && request.method() === "POST") {
      await route.fulfill({ status: 201, json: { status: "created", expires_at: 1900 } });
      return;
    }
    if (path === "/api/v1/shade/browser/tabs" && request.method() === "GET") {
      await route.fulfill({ status: 200, json: { tabs: [{ id: "abcdef12-3456", title: "New tab", url: "about:blank" }] } });
      return;
    }
    if (path === "/api/v1/shade/browser/screenshot" && request.method() === "POST") {
      await route.fulfill({ status: 200, contentType: "image/jpeg", body: "fake-jpeg" });
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "unexpected request" } });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/shade");
  await page.getByRole("button", { name: "Start private session" }).click();
  await expect(page.locator("#shade-screen")).toBeVisible();
  await expect(page.locator("#shade-status")).toHaveText("TOR BROWSER · CONNECTED");
  await expect(page.locator(".shade-tab")).toHaveCount(1);
  await expect(page.getByRole("button", { name: "New identity" })).toBeEnabled();
  expect(calls).toContain("POST /api/v1/shade/session");
  expect(calls).toContain("GET /api/v1/shade/browser/tabs");
  expect(calls).toContain("POST /api/v1/shade/browser/screenshot");
  const dimensions = await page.evaluate(() => ({
    documentWidth: document.documentElement.scrollWidth,
    viewportWidth: window.innerWidth,
  }));
  expect(dimensions.documentWidth).toBeLessThanOrEqual(dimensions.viewportWidth);
});
