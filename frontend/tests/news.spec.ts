import { expect, test } from "@playwright/test";

test("news workspace opens and protects the feed behind Satori sign-in", async ({ page }) => {
  await page.goto("/");
  const trigger = page.getByRole("button", { name: "Новости", exact: true });
  await trigger.click();
  const panel = page.getByRole("complementary", { name: "Новости и события" });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("heading", { name: "Новости и события" })).toBeVisible();
  await expect(panel.locator("[data-news-status]")).toContainText("войдите в Satori");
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

test("event coverage explains partial results, duplicates and recorded provenance safely", async ({ page }) => {
  await page.goto("/");
  const html = await page.evaluate(async () => {
    const coverage = await import("/src/news-coverage.ts");
    return coverage.renderEventCoverage({
      publication_count: 1,
      item_limit: 1,
      items_truncated: true,
      coverage_truncated: true,
      analysis_scope: "returned_subset",
      analysis_is_complete: false,
      page_offset: 0,
      previous_offset: null,
      next_offset: 50,
      source_count: 1,
      publisher_count: 1,
      exact_duplicate_group_count: 1,
      duplicate_groups: [{
        group_id: "sha256:0123456789abcdef",
        method: "exact_extracted_content_sha256",
        publication_count: 2,
        source_count: 2,
        publisher_count: 2,
        origin_status: "unknown",
        document_version_ids: ["doc-a", "doc-b"],
      }],
      probable_headline_candidates: [{
        method: "normalized_headline_similarity_v1",
        similarity: 0.95,
        document_version_ids: ["doc-a", "doc-c"],
        publisher_names: ["Publisher A", "Publisher C"],
        origin_status: "unknown",
        interpretation: "Manual review required.",
      }],
      provenance_edges: [{
        child_document_version_id: "doc-a",
        child_title: "<img src=x onerror=alert(1)>",
        child_url: "javascript:alert(1)",
        child_source: "Publisher A",
        parent_document_version_id: "doc-b",
        parent_title: "Original report",
        parent_url: "https://example.org/original",
        parent_source: "Publisher B",
        relation_type: "republished_from",
        confidence: 0.8,
        method: "publisher_credit",
        recorded_at: "2026-12-30T10:00:00Z",
        origin_status: "unknown",
      }],
      provenance_edge_limit: 200,
      provenance_edges_truncated: true,
      items: [{
        document_version_id: "doc-a",
        title: "<script>alert(1)</script>",
        published_at: null,
        collected_at: null,
        url: "javascript:alert(1)",
        relation_types: ["reports"],
        source: {
          id: "source-a",
          name: "Outlet A",
          publisher_id: "publisher-a",
          publisher_name: "Publisher A",
          country_code: "UA",
          reliability_grade: "B",
        },
      }],
      interpretation: "Counts do not prove truth.",
    });
  });
  await page.locator("body").evaluate((body, markup) => {
    const node = document.createElement("section");
    node.id = "coverage-test";
    node.innerHTML = markup;
    body.append(node);
  }, html);
  const coverage = page.locator("#coverage-test");
  await expect(coverage.getByText(/только часть публикаций/i)).toBeVisible();
  await expect(coverage.getByText("Анализ только показанной части")).toBeVisible();
  await expect(coverage.getByRole("button", { name: "Следующая страница" })).toBeVisible();
  await expect(coverage.getByText("Показаны публикации 1–1")).toBeVisible();
  await expect(coverage.getByText("страница 1")).toBeVisible();
  await expect(coverage.getByText(/Список связей ограничен/i)).toBeVisible();
  await expect(coverage.getByText(/Точные совпадения содержимого/i)).toBeVisible();
  await expect(coverage.getByText(/Похожие заголовки/i)).toBeVisible();
  await expect(coverage.getByText(/Зафиксированные связи происхождения/i)).toBeVisible();
  await expect(coverage.locator("script, img")).toHaveCount(0);
  await expect(coverage.locator('a[href^="javascript:"]')).toHaveCount(0);
  await expect(coverage.locator('a[href="https://example.org/original"]')).toHaveCount(1);
});


test("event coverage renders API-provided previous-page offset and empty-page state", async ({ page }) => {
  await page.goto("/");
  const html = await page.evaluate(async () => {
    const coverage = await import("/src/news-coverage.ts");
    return coverage.renderEventCoverage({
      publication_count: 0, item_limit: 50, items_truncated: false,
      coverage_truncated: true, analysis_scope: "returned_subset",
      analysis_is_complete: false, page_offset: 50, previous_offset: 0,
      next_offset: null, source_count: 0, publisher_count: 0,
      exact_duplicate_group_count: 0, duplicate_groups: [],
      probable_headline_candidates: [], provenance_edges: [],
      provenance_edge_limit: 200, provenance_edges_truncated: false,
      items: [], interpretation: "Пустая страница.",
    });
  });
  await page.locator("body").evaluate((body, markup) => {
    const node = document.createElement("section");
    node.id = "empty-coverage-test"; node.innerHTML = markup; body.append(node);
  }, html);
  const coverage = page.locator("#empty-coverage-test");
  await expect(coverage.getByText("На этой странице публикаций нет")).toBeVisible();
  await expect(coverage.getByText("страница 2")).toBeVisible();
  await expect(coverage.getByRole("button", { name: "Предыдущая страница" })).toHaveAttribute("data-coverage-offset", "0");
  await expect(coverage.getByRole("button", { name: "Следующая страница" })).toHaveCount(0);
});
