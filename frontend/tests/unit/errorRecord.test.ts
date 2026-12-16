import { describe, expect, it } from "vitest";

import { compactSpotQuery, MAX_QUERY_CHARS, summariseOutline } from "@/lib/errorRecord";

// A named area as the frontend sends it after geocoding: a big outline.
const ring = (n: number): number[][] =>
  Array.from({ length: n }, (_, i) => [7.0 + (i % 1000) / 10000, 50.7 + Math.floor(i / 1000) / 1000]);

const AREA_QUERY = {
  area: {
    type: "area",
    value: "Bonn",
    geometry: { type: "Polygon", coordinates: [ring(20_000)] },
  },
  edges: [],
  nodes: [{ id: 0, type: "nwr", name: "cafe", filters: [{ key: "amenity", operator: "=", value: "cafe" }] }],
};

describe("an error record keeps the area as a box and a hash", () => {
  it("replaces the outline by its type, box, points and hash", () => {
    const compact = compactSpotQuery(AREA_QUERY) as typeof AREA_QUERY;
    expect(JSON.stringify(AREA_QUERY).length).toBeGreaterThan(300_000);
    expect(JSON.stringify(compact).length).toBeLessThan(1_000);
    expect(compact.area.value).toBe("Bonn");
    expect(compact.nodes).toEqual(AREA_QUERY.nodes);
    expect(compact.area.geometry).toMatchObject({
      summarised: true,
      type: "Polygon",
      points: 20_000,
      bbox: [7.0, 50.7, 7.0999, 50.719],
    });
    // The input is left as it is.
    expect(AREA_QUERY.area.geometry.type).toBe("Polygon");
    expect("coordinates" in AREA_QUERY.area.geometry).toBe(true);
  });

  it("gives equal outlines the same hash, different ones another", () => {
    const a = summariseOutline({ type: "Polygon", coordinates: [ring(10)] });
    const b = summariseOutline({ type: "Polygon", coordinates: [ring(10)] });
    const c = summariseOutline({ type: "Polygon", coordinates: [ring(11)] });
    expect(a.hash).toMatch(/^[0-9a-f]{8}$/);
    expect(a.hash).toBe(b.hash);
    expect(a.hash).not.toBe(c.hash);
  });

  it("reads Features and collections, and keeps a box query and odd values", () => {
    const feature = summariseOutline({
      type: "FeatureCollection",
      features: [{ type: "Feature", geometry: { type: "MultiPolygon", coordinates: [[ring(3)]] } }],
    });
    expect(feature.points).toBe(3);
    const bbox = { area: { type: "bbox", bbox: [7, 50, 7.1, 50.1] }, nodes: [] };
    expect(compactSpotQuery(bbox)).toEqual(bbox);
    expect(compactSpotQuery(undefined)).toBeUndefined();
    expect(compactSpotQuery("text")).toBe("text");
    const once = compactSpotQuery(AREA_QUERY);
    expect(compactSpotQuery(once)).toEqual(once);
  });

  it("cuts a search that is still too long to text", () => {
    const long = { area: { type: "bbox", bbox: [0, 0, 1, 1] }, nodes: [{ name: "x".repeat(20_000) }] };
    const compact = compactSpotQuery(long) as { clipped: boolean; json: string };
    expect(compact.clipped).toBe(true);
    expect(compact.json.length).toBeLessThanOrEqual(MAX_QUERY_CHARS + 1);
  });
});
