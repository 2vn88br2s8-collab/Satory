export type SatoryOsmLayer =
  | "industrial-sites"
  | "government-institutions"
  | "places-and-landmarks"
  | "telephone-directory";

export function createSatoryMapRequest(
  apiBaseUrl: string,
  origin: string,
  layer: SatoryOsmLayer,
  bbox: string,
  token: string,
  signal?: AbortSignal,
): { url: string; init: RequestInit } {
  if (!token.trim()) throw new Error("A bearer access token is required.");
  const coordinates = bbox.split(",").map(Number);
  if (coordinates.length !== 4 || !coordinates.every(Number.isFinite)) {
    throw new Error("Invalid map bounding box.");
  }
  const [south, west, north, east] = coordinates;
  if (south < -90 || north > 90 || west < -180 || east > 180 ||
      south >= north || west >= east) {
    throw new Error("Invalid map bounding box.");
  }
  const base = apiBaseUrl.replace(/\\/+$/, "");
  const endpoint = new URL(base + "/api/v1/map/osm", origin);
  endpoint.search = new URLSearchParams({
    layer,
    west: String(west),
    south: String(south),
    east: String(east),
    north: String(north),
  }).toString();
  return {
    url: endpoint.toString(),
    init: {
      method: "GET",
      headers: { Accept: "application/json", Authorization: "Bearer " + token },
      credentials: "omit",
      signal,
    },
  };
}
