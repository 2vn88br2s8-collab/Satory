export type OSMElement = {
  type?: string; id?: number; lat?: number; lon?: number;
  center?: { lat?: number; lon?: number }; tags?: Record<string, string>;
};

export function overpassCollection(elements: unknown[]): {
  type: "FeatureCollection";
  features: Array<{ type: "Feature"; id: string; geometry: { type: "Point"; coordinates: [number, number] }; properties: Record<string, unknown> }>;
} {
  const features: Array<{ type: "Feature"; id: string; geometry: { type: "Point"; coordinates: [number, number] }; properties: Record<string, unknown> }> = [];
  const features: object[] = [];
  for (const raw of elements) {
    if (!raw || typeof raw !== "object") continue;
    const element = raw as OSMElement;
    const lat = element.lat ?? element.center?.lat;
    const lon = element.lon ?? element.center?.lon;
    if (typeof lat !== "number" || typeof lon !== "number" ||
        !Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) continue;
    const tags = element.tags ?? {};
    features.push({
      type: "Feature",
      id: String(element.type ?? "osm") + "/" + String(element.id ?? ""),
      geometry: { type: "Point", coordinates: [lon, lat] },
      properties: {
        name: tags.name ?? tags["name:en"] ?? "Unnamed facility",
        industrial: tags.industrial ?? "", man_made: tags.man_made ?? "",
        power: tags.power ?? "", product: tags.product ?? "", operator: tags.operator ?? "",
        government: tags.government ?? "", office: tags.office ?? "", amenity: tags.amenity ?? "",
        shop: tags.shop ?? "", healthcare: tags.healthcare ?? "", craft: tags.craft ?? "",
        public_transport: tags.public_transport ?? "",
        diplomatic: tags.diplomatic ?? "", tourism: tags.tourism ?? "", historic: tags.historic ?? "",
        leisure: tags.leisure ?? "", natural: tags.natural ?? "", aeroway: tags.aeroway ?? "",
        railway: tags.railway ?? "",
        description: tags.description ?? tags["description:en"] ?? "", website: tags.website ?? "",
        wikidata: tags.wikidata ?? "", wikipedia: tags.wikipedia ?? "",
        opening_hours: tags.opening_hours ?? "",
        addr_street: tags["addr:street"] ?? "", addr_housenumber: tags["addr:housenumber"] ?? "",
        addr_place: tags["addr:place"] ?? "", addr_city: tags["addr:city"] ?? "",
        addr_postcode: tags["addr:postcode"] ?? "", addr_country: tags["addr:country"] ?? "",
        address: tags["addr:full"] ?? [
          tags["addr:street"] && [tags["addr:street"], tags["addr:housenumber"]].filter(Boolean).join(" "),
          tags["addr:place"], tags["addr:city"], tags["addr:postcode"], tags["addr:country"],
        ].filter(Boolean).join(", "),
        phone: tags.phone ?? "", contact_phone: tags["contact:phone"] ?? "",
        fax: tags.fax ?? tags["contact:fax"] ?? "",
        source: "OpenStreetMap", osm_type: element.type ?? "", osm_id: element.id ?? "",
        osm_url: "https://www.openstreetmap.org/" + String(element.type ?? "node") + "/" + String(element.id ?? ""),
        location_precision: element.type === "node" ? "node coordinate" : "way/relation centre",
      },
    });
  }
  return { type: "FeatureCollection", features };
}
