import { expect, test } from "@playwright/test";

test("globe shell renders and thematic layer controls remain interactive", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Слои планеты" })).toBeVisible();
  await expect(page.locator("#globe")).toBeVisible();
  const expectedLayers = [
    "earthquakes",
    "weather-alerts",
    "industrial-sites",
    "mineral-resources",
    "economic-zones",
    "government-institutions",
    "places-and-landmarks",
    "telephone-directory",
  ];
  await expect(page.locator("[data-layer]")).toHaveCount(expectedLayers.length);
  for (const layer of expectedLayers) {
    await expect(page.locator(`[data-layer="${layer}"]`)).toBeVisible();
    await expect(page.locator(`[data-layer="${layer}"]`)).not.toBeChecked();
  }
  const government = page.locator('[data-layer="government-institutions"]');
  await government.check();
  await expect(government).toBeChecked();
  await expect(page.getByRole("status")).toContainText("Приблизьте глобус");
  await government.uncheck();
  await expect(government).not.toBeChecked();
  await expect(page.getByRole("status")).toHaveText("Слой выключен.");
});

test("regional OSM layers enforce zoom bounds and can be disabled cleanly", async ({ page }) => {
  await page.goto("/");
  for (const layer of [
    "government-institutions",
    "places-and-landmarks",
    "telephone-directory",
  ]) {
    const control = page.locator(`[data-layer="${layer}"]`);
    await control.check();
    await expect(control).toBeChecked();
    await expect(page.getByRole("status")).toContainText("Приблизьте глобус");
    await control.uncheck();
    await expect(control).not.toBeChecked();
    await expect(page.getByRole("status")).toHaveText("Слой выключен.");
  }
});

test("OSM map requests use the authenticated Satory API, not public Overpass", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { createSatoryMapRequest } = await import("/src/satory-map.ts");
    const request = createSatoryMapRequest(
      "https://api.satory.example/",
      window.location.origin,
      "government-institutions",
      "46.40,30.60,46.50,30.80",
      "test-access-token",
    );
    const url = new URL(request.url);
    const headers = new Headers(request.init.headers);
    let missingTokenRejected = false;
    let invalidBoundsRejected = false;
    try {
      createSatoryMapRequest("", window.location.origin, "industrial-sites", "0,0,1,1", "");
    } catch {
      missingTokenRejected = true;
    }
    try {
      createSatoryMapRequest("", window.location.origin, "industrial-sites", "91,0,92,1", "token");
    } catch {
      invalidBoundsRejected = true;
    }
    return {
      origin: url.origin,
      pathname: url.pathname,
      layer: url.searchParams.get("layer"),
      west: url.searchParams.get("west"),
      south: url.searchParams.get("south"),
      east: url.searchParams.get("east"),
      north: url.searchParams.get("north"),
      authorization: headers.get("authorization"),
      credentials: request.init.credentials,
      method: request.init.method,
      missingTokenRejected,
      invalidBoundsRejected,
    };
  });
  expect(result).toEqual({
    origin: "https://api.satory.example",
    pathname: "/api/v1/map/osm",
    layer: "government-institutions",
    west: "30.6",
    south: "46.4",
    east: "30.8",
    north: "46.5",
    authorization: "Bearer test-access-token",
    credentials: "omit",
    method: "GET",
    missingTokenRejected: true,
    invalidBoundsRejected: true,
  });
});

test("telephone directory excludes the same residential building types as the API", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { selectPublicPhoneDirectoryElements } = await import("/src/phone-directory.ts");
    const residentialTypes = [
      "apartments", "bungalow", "cabin", "detached", "dormitory", "farm",
      "ger", "house", "houseboat", "residential", "semidetached_house",
      "static_caravan", "terrace",
    ];
    const records = residentialTypes.map((building, index) => ({
      id: index + 1,
      tags: {
        name: `Residential ${building}`,
        amenity: "cafe",
        phone: "+100",
        building,
      },
    }));
    records.push(
      { id: 20, tags: { name: "Public Cafe", amenity: "cafe", phone: "+101" } },
      { id: 21, tags: { name: "Public Office", office: "company", "contact:phone": "+102" } },
      { id: 22, tags: { name: "Unclassified", phone: "+103" } },
      { id: 23, tags: { "name:en": "English-only public POI", amenity: "library", phone: "+104" } },
      { id: 24, tags: { name: "Residential building part", amenity: "cafe", phone: "+105", "building:part": "house" } },
    );
    const selected = selectPublicPhoneDirectoryElements(records);
    return {
      ids: selected.elements.map((item: { id: number }) => item.id),
      candidateCount: selected.candidateCount,
    };
  });
  expect(result).toEqual({ ids: [20, 21, 23], candidateCount: 3 });
});

test("Overpass response cache expires entries and enforces LRU and byte limits", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { OverpassResponseCache } = await import("/src/overpass-cache.ts");
    const cache = new OverpassResponseCache<{ value: string }>({
      ttlMs: 100,
      maxEntries: 2,
      maxBytes: 10,
    });
    cache.set("a", { value: "A" }, 4, 0);
    cache.set("b", { value: "B" }, 4, 0);
    const firstHit = cache.get("a", 1)?.value ?? null;
    cache.set("c", { value: "C" }, 4, 2);
    const evictedLeastRecentlyUsed = cache.get("b", 3) === undefined;
    const retainedRecent = cache.get("a", 3)?.value ?? null;
    cache.set("oversized", { value: "X" }, 11, 4);
    const oversizedRejected = cache.get("oversized", 5) === undefined;
    const expired = cache.get("a", 102) === undefined;
    return { firstHit, evictedLeastRecentlyUsed, retainedRecent, oversizedRejected, expired };
  });
  expect(result).toEqual({
    firstHit: "A",
    evictedLeastRecentlyUsed: true,
    retainedRecent: "A",
    oversizedRejected: true,
    expired: true,
  });
});

test("OIDC browser client fails closed when public-client configuration is absent", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const oidc = await import("/src/oidc.ts");
    return { configured: oidc.isOidcConfigured(), token: oidc.getAccessToken() };
  });
  expect(result).toEqual({ configured: false, token: null });
});

test("OIDC discovery retries after a temporary provider failure", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { fetchOidcDiscovery } = await import("/src/oidc.ts");
    let attempts = 0;
    const fetcher = async () => {
      attempts += 1;
      if (attempts === 1) return new Response("temporarily unavailable", { status: 503 });
      return new Response(JSON.stringify({
        issuer: "https://identity.example.test/",
        authorization_endpoint: "https://identity.example.test/authorize",
        token_endpoint: "https://identity.example.test/token",
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    };
    let firstAttemptRejected = false;
    try {
      await fetchOidcDiscovery("https://identity.example.test/", fetcher);
    } catch {
      firstAttemptRejected = true;
    }
    const recovered = await fetchOidcDiscovery("https://identity.example.test/", fetcher);
    return {
      firstAttemptRejected,
      attempts,
      issuer: recovered.issuer,
      tokenEndpoint: recovered.token_endpoint,
    };
  });
  expect(result).toEqual({
    firstAttemptRejected: true,
    attempts: 2,
    issuer: "https://identity.example.test/",
    tokenEndpoint: "https://identity.example.test/token",
  });
});

test("OSM feature normalization preserves coordinates and source metadata", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { overpassCollection } = await import("/src/osm-features.ts");
    return overpassCollection([
      {
        type: "way",
        id: 123,
        center: { lat: 46.4825, lon: 30.7233 },
        tags: {
          name: "Public Research Centre",
          website: "https://example.org",
          "addr:street": "Deribasivska",
          "addr:housenumber": "1",
          "addr:city": "Odesa",
          phone: "+380000000000",
          "contact:fax": "+380000000001",
          wikidata: "Q123",
        },
      },
      { type: "node", id: 124, lat: 91, lon: 30, tags: { name: "Invalid latitude" } },
      { type: "node", id: 125, lat: 46, lon: Number.NaN, tags: { name: "Invalid longitude" } },
      { type: "node", id: 126, lat: 46.5, lon: 30.7, tags: { "name:en": "English name" } },
    ]);
  });
  expect(result.features).toHaveLength(2);
  expect(result.features[0]).toMatchObject({
    id: "way/123",
    geometry: { type: "Point", coordinates: [30.7233, 46.4825] },
    properties: {
      name: "Public Research Centre",
      address: "Deribasivska 1, Odesa",
      website: "https://example.org",
      phone: "+380000000000",
      fax: "+380000000001",
      wikidata: "Q123",
      source: "OpenStreetMap",
      osm_type: "way",
      osm_id: 123,
      osm_url: "https://www.openstreetmap.org/way/123",
      location_precision: "way/relation centre",
    },
  });
  expect(result.features[1].properties.name).toBe("English name");
});

test("OSM response-body abort is treated as cancellation, not a layer error", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { readMapPayload } = await import("/src/map-response.ts");
    const aborter = new AbortController();
    let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        streamController = controller;
        controller.enqueue(new TextEncoder().encode("{"));
      },
    });
    const response = new Response(stream);
    const pending = readMapPayload<{ elements: unknown[] }>(response, aborter.signal);
    await Promise.resolve();
    aborter.abort();
    streamController?.error(new DOMException("Aborted", "AbortError"));
    const cancelled = await pending;
    return { cancelled: cancelled === null };
  });
  expect(result.cancelled).toBe(true);
});

test("telephone directory excludes private access and inactive POIs consistently", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { selectPublicPhoneDirectoryElements } = await import("/src/phone-directory.ts");
    const restrictions = [
      { access: "private" },
      { access: "no" },
      { disused: "yes" },
      { abandoned: "1" },
      { demolished: "true" },
      { removed: "yes" },
    ];
    const records = restrictions.map((restriction, index) => ({
      id: index + 1,
      tags: {
        name: "Restricted " + index,
        amenity: "cafe",
        phone: "+100",
        ...restriction,
      },
    }));
    records.push({
      id: 20,
      tags: {
        name: "Open public contact",
        amenity: "cafe",
        phone: "+101",
        access: "yes",
        disused: "no",
        abandoned: "no",
        demolished: "no",
        removed: "no",
      },
    });
    const selected = selectPublicPhoneDirectoryElements(records);
    return {
      ids: selected.elements.map((item: { id: number }) => item.id),
      candidateCount: selected.candidateCount,
    };
  });
  expect(result).toEqual({ ids: [20], candidateCount: 1 });
});
