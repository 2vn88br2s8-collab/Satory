import { expect, test } from "@playwright/test";

test("phone directory excludes private-access and inactive POIs", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const { selectPublicPhoneDirectoryElements } = await import("/src/phone-directory.ts");
    const restrictions = [
      { access: "private" },
      { access: "no" },
      { disused: "yes" },
      { abandoned: "yes" },
      { demolished: "yes" },
      { removed: "yes" },
    ];
    const records = restrictions.map((restriction, index) => ({
      id: index + 1,
      tags: {
        name: "Listed business",
        amenity: "cafe",
        phone: "+100",
        ...restriction,
      },
    }));
    records.push({
      id: 99,
      tags: { name: "Public library", amenity: "library", phone: "+101", access: "yes" },
    });
    const selected = selectPublicPhoneDirectoryElements(records);
    return {
      ids: selected.elements.map((item: { id: number }) => item.id),
      candidateCount: selected.candidateCount,
    };
  });
  expect(result).toEqual({ ids: [99], candidateCount: 1 });
});
