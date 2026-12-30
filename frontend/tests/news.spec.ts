import { expect, test } from "@playwright/test";

test("news workspace opens and protects the feed behind Satory sign-in", async ({ page }) => {
  await page.goto("/");
  const trigger = page.getByRole("button", { name: "Новости", exact: true });
  await trigger.click();
  const panel = page.getByRole("complementary", { name: "Новости и события" });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("heading", { name: "Новости и события" })).toBeVisible();
  await expect(panel.locator("[data-news-status]")).toContainText("войдите в Satory");
  await expect(panel.locator("[name=q]")).toBeVisible();
  await expect(panel.locator("[name=geolocated_only]")).toBeVisible();
  await expect(panel.locator("[name=source]")).toBeVisible();
  await expect(panel.locator("[data-event-coverage]")).toBeAttached();
  await expect(panel.locator("[name=current_view_only]")).toBeVisible();
  await expect(panel.getByRole("heading", { name: "Проверка утверждений" })).toBeVisible();
  await expect(panel.locator("[name=factcheck_q]")).toBeVisible();
  await expect(panel.locator("[name=factcheck_site]")).toBeVisible();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await panel.getByRole("button", { name: "Закрыть новости" }).click();
  await expect(panel).toBeHidden();
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
});
