export type CoverageItem = {
  document_version_id: string;
  title: string | null;
  published_at: string | null;
  collected_at: string | null;
  url: string | null;
  relation_types: string[];
  source: {
    id: string;
    name: string;
    publisher_id: string | null;
    publisher_name: string;
    country_code: string | null;
    reliability_grade: string | null;
  };
  duplicate_group_id?: string;
  duplicate_publication_count?: number;
  duplicate_source_count?: number;
  duplicate_publisher_count?: number;
  duplicate_method?: string;
  origin_status?: string;
};
export type CoveragePayload = {
  publication_count: number;
  item_limit: number;
  items_truncated: boolean;
  coverage_truncated: boolean;
  analysis_scope: "returned_subset" | "complete_event";
  analysis_is_complete: boolean;
  page_offset: number;
  previous_offset: number | null;
  next_offset: number | null;
  source_count: number;
  publisher_count: number;
  exact_duplicate_group_count: number;
  duplicate_groups: Array<{
    group_id: string;
    method: string;
    publication_count: number;
    source_count: number;
    publisher_count: number;
    origin_status: string;
    document_version_ids: string[];
  }>;
  probable_headline_candidates: Array<{
    method: string;
    similarity: number;
    document_version_ids: string[];
    publisher_names: string[];
    origin_status: string;
    interpretation: string;
  }>;
  provenance_edges: Array<{
    child_document_version_id: string;
    child_title: string | null;
    child_url: string | null;
    child_source: string | null;
    parent_document_version_id: string | null;
    parent_title: string | null;
    parent_url: string | null;
    parent_source: string | null;
    relation_type: string;
    confidence: number | null;
    method: string | null;
    recorded_at: string | null;
    origin_status: string;
  }>;
  provenance_edge_limit: number;
  provenance_edges_truncated: boolean;
  items: CoverageItem[];
  interpretation: string;
};

function escapeHtml(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character] ?? character);
}
function safeExternalUrl(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch { return null; }
}
function sourceLink(url: string | null, label: string): string {
  const safe = safeExternalUrl(url);
  return safe ? '<a href="' + escapeHtml(safe) +
    '" target="_blank" rel="noopener noreferrer">' + escapeHtml(label) + '</a>' : "";
}

export function renderEventCoverage(payload: CoveragePayload): string {
  const coverageWarning = payload.coverage_truncated
    ? '<p class="coverage-warning" role="status">Показана только часть публикаций: ' +
      payload.publication_count + ' публикаций показано (лимит ' + payload.item_limit +
      '). Числа источников и издателей, а также поиск совпадений рассчитаны только по показанной части.</p>'
    : "";
  const duplicateMarkup = payload.duplicate_groups.length
    ? '<section class="coverage-section"><h4>Точные совпадения содержимого</h4>' +
      payload.duplicate_groups.map((group) =>
        '<article class="coverage-card"><b>' + group.publication_count +
        ' публикации · ' + group.source_count + ' источника · ' + group.publisher_count +
        ' издателя</b><p>Метод: SHA-256 извлечённого содержимого. Происхождение: не установлено.</p>' +
        '<small>' + escapeHtml(group.group_id) + '</small></article>'
      ).join("") + '</section>'
    : '<p class="coverage-muted">Точных совпадений содержимого среди показанных публикаций не найдено.</p>';
  const headlineMarkup = payload.probable_headline_candidates.length
    ? '<section class="coverage-section"><h4>Похожие заголовки · ручная проверка</h4>' +
      payload.probable_headline_candidates.map((candidate) =>
        '<article class="coverage-card"><b>Сходство ' +
        escapeHtml((candidate.similarity * 100).toFixed(1)) + '%</b><p>' +
        escapeHtml(candidate.publisher_names.join(" · ")) +
        '</p><small>Сходство заголовков не доказывает копирование или общий первоисточник.</small></article>'
      ).join("") + '</section>'
    : "";
  const lineageMarkup = payload.provenance_edges.length
    ? '<section class="coverage-section"><h4>Зафиксированные связи происхождения</h4>' +
      payload.provenance_edges.map((edge) =>
        '<article class="coverage-card"><b>' +
        escapeHtml(edge.child_source || "Неизвестный источник") + ' → ' +
        escapeHtml(edge.parent_source || "Родитель не разрешён") + '</b><p>' +
        escapeHtml(edge.relation_type) + (edge.confidence === null ? "" :
          ' · уверенность записи ' + escapeHtml((edge.confidence * 100).toFixed(0)) + '%') +
        '</p><p>' + escapeHtml(edge.child_title || "Публикация") + ' → ' +
        escapeHtml(edge.parent_title || "Неизвестная родительская публикация") +
        '</p><div class="coverage-links">' + sourceLink(edge.child_url, "Дочерняя публикация") +
        sourceLink(edge.parent_url, "Родительская публикация") +
        '</div><small>Метод: ' + escapeHtml(edge.method || "не указан") +
        ' · происхождение независимо не подтверждено.</small></article>'
      ).join("") + '</section>'
    : '<p class="coverage-muted">Явные связи происхождения не зарегистрированы.</p>';
  const lineageWarning = payload.provenance_edges_truncated
    ? '<p class="coverage-warning" role="status">Список связей ограничен первыми ' +
      payload.provenance_edge_limit + ' записями; часть связей не показана.</p>'
    : "";
  const itemsMarkup = payload.items.map((item) => {
    const duplicate = item.duplicate_group_id
      ? '<small class="coverage-duplicate">Точная группа совпадений: ' +
        escapeHtml(item.duplicate_group_id) + '</small>' : "";
    return '<article class="coverage-card"><div><b>' +
      escapeHtml(item.source.publisher_name || item.source.name) +
      '</b><span>' + escapeHtml(item.source.country_code || "GLOBAL") + '</span></div><h5>' +
      escapeHtml(item.title || "Публикация") + '</h5><p>' +
      escapeHtml(item.relation_types.join(" · ") || "Связана с событием") +
      '</p><small>' + escapeHtml(item.source.reliability_grade || "Надёжность не оценена") +
      ' · ' + escapeHtml(item.published_at || "Дата публикации не указана") +
      '</small><div class="coverage-links">' + sourceLink(item.url, "Открыть источник") +
      '</div>' + duplicate + '</article>';
  }).join("");
  const scopeLabel = payload.analysis_is_complete && payload.analysis_scope === "complete_event"
    ? "Анализ полного набора связей"
    : "Анализ только показанной части";
  const pageStart = payload.publication_count ? payload.page_offset + 1 : 0;
  const pageEnd = payload.page_offset + payload.publication_count;
  const pageLabel = payload.publication_count
    ? "Показаны публикации " + pageStart + "–" + pageEnd
    : "На этой странице публикаций нет";
  const pageNumber = Math.floor(payload.page_offset / Math.max(1, payload.item_limit)) + 1;
  return '<h3>Источники события</h3><p class="coverage-summary"><b>' + scopeLabel +
    '</b></p><p class="coverage-summary"><b>' + pageLabel + '</b> · страница ' + pageNumber +
    '</p><p class="coverage-summary"><b>На странице:</b> ' +
    payload.publication_count + ' · <b>источников:</b> ' + payload.source_count +
    ' · <b>издателей:</b> ' + payload.publisher_count + '</p>' + coverageWarning +
    '<div class="coverage-section"><h4>Публикации</h4>' + itemsMarkup + '</div>' +
    duplicateMarkup + headlineMarkup + lineageMarkup + lineageWarning +
    '<p class="coverage-muted">' + escapeHtml(payload.interpretation) +
    ' Число источников не равно числу независимых подтверждений.</p>' +
    '<nav class="coverage-pagination" aria-label="Страницы источников">' +
    (payload.previous_offset !== null
      ? '<button type="button" data-coverage-offset="' + payload.previous_offset +
        '">Предыдущая страница</button>' : '') +
    (payload.next_offset !== null
      ? '<button type="button" data-coverage-offset="' + payload.next_offset +
        '">Следующая страница</button>' : '') +
    '</nav>';
}
