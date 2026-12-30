export type PhoneDirectorySelection = {
  elements: unknown[];
  candidateCount: number;
  wasTruncated: boolean;
};

type PhoneDirectoryElement = {
  id?: number;
  tags?: Record<string, string>;
};

const PUBLIC_POI_TAGS = [
  "amenity", "shop", "office", "tourism", "healthcare", "craft",
  "public_transport", "government", "diplomatic", "industrial",
  "power", "aeroway", "railway",
] as const;

const RESIDENTIAL_BUILDING_TYPES = new Set([
  "apartments", "bungalow", "cabin", "detached", "dormitory", "farm",
  "ger", "house", "houseboat", "residential", "semidetached_house",
  "static_caravan", "terrace",
]);

export function selectPublicPhoneDirectoryElements(
  elements: unknown[],
  limit = 5000,
): PhoneDirectorySelection {
  const candidates = elements.filter((raw) => {
    if (!raw || typeof raw !== "object") return false;
    const tags = (raw as PhoneDirectoryElement).tags ?? {};
    const hasName = Boolean(tags.name || tags["name:en"]);
    const hasPhone = Boolean(tags.phone || tags["contact:phone"]);
    const isPublicPoi = PUBLIC_POI_TAGS.some((key) => Boolean(tags[key]));
    const isResidential = RESIDENTIAL_BUILDING_TYPES.has(tags.building) ||
      RESIDENTIAL_BUILDING_TYPES.has(tags["building:part"]);
    const isPrivateAccess = tags.access === "private" || tags.access === "no";
    const isInactive = ["disused", "abandoned", "demolished", "removed"]
      .some((key) => ["yes", "1", "true"].includes(tags[key]));
    return hasName && hasPhone && isPublicPoi && !isResidential &&
      !isPrivateAccess && !isInactive;
  });
  return {
    elements: candidates.slice(0, limit),
    candidateCount: candidates.length,
    wasTruncated: candidates.length > limit,
  };
}
