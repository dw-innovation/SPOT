import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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

// ---- the stored record and the route, with a fake database ----

const inserted: Record<string, unknown>[] = [];
const counted: Record<string, unknown>[] = [];
let recentCount = 0;
vi.mock("@/lib/db", () => ({
  connectToDatabase: async () => ({
    collection: () => ({
      insertOne: async (doc: Record<string, unknown>) => {
        inserted.push(doc);
        return { acknowledged: true };
      },
      countDocuments: async (filter: Record<string, unknown>) => {
        counted.push(filter);
        return recentCount;
      },
      // The users of these tests agreed that what they type is stored, to the
      // current wording (an agreement to an older one no longer counts).
      findOne: async () => ({
        _id: "user",
        agreed: true,
        version: (await import("@/lib/consent")).CONSENT_VERSION,
      }),
    }),
  }),
  ensureIndexes: async () => undefined,
}));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
const session = vi.fn();
vi.mock("next-auth", () => ({ getServerSession: () => session() }));

const report = (body: string) =>
  new NextRequest("http://spot.example/api/trackError", {
    method: "POST",
    headers: { "Content-Type": "application/json", "user-agent": "test" },
    body,
  });

describe("error records are capped and written by signed-in users only", () => {
  beforeEach(() => {
    inserted.length = 0;
    counted.length = 0;
    recentCount = 0;
    session.mockReset();
  });
  afterEach(() => vi.unstubAllEnvs());

  it("stores the record of a server route with the outline summarised", async () => {
    const { persistErrorReport } = await import("@/lib/errorReporting.server");
    await persistErrorReport({
      errorType: "upstreamError",
      severity: "error",
      source: "server",
      spotQuery: AREA_QUERY,
      consent: { agreed: true, version: "draft" },
    });
    expect(inserted).toHaveLength(1);
    const stored = JSON.stringify(inserted[0]);
    expect(stored.length).toBeLessThan(2_000);
    expect(inserted[0].spotQuery).toMatchObject({ area: { value: "Bonn", geometry: { points: 20_000 } } });
  });

  it("refuses a report without a session and stores nothing", async () => {
    session.mockResolvedValue(null);
    const { POST } = await import("../../src/app/api/trackError/route");
    const response = await POST(report(JSON.stringify({ errorType: "x" })));
    expect(response.status).toBe(401);
    expect(inserted).toHaveLength(0);
  });

  it("refuses a body over 16 KB", async () => {
    session.mockResolvedValue({ user: { name: "Ann", email: "ann@example.org" } });
    const { POST } = await import("../../src/app/api/trackError/route");
    const response = await POST(report(JSON.stringify({ errorType: "x", message: "m".repeat(17_000) })));
    expect(response.status).toBe(413);
    expect(inserted).toHaveLength(0);
  });

  it("counts the 16 KB in bytes, not characters", async () => {
    session.mockResolvedValue({ user: { name: "Dee", email: "dee@example.org" } });
    const { POST } = await import("../../src/app/api/trackError/route");
    const response = await POST(report(JSON.stringify({ errorType: "x", message: "\u00fc".repeat(9_000) })));
    expect(response.status).toBe(413);
    expect(inserted).toHaveLength(0);
  });

  it("stores a signed-in user's report, its query summarised, under the user's id", async () => {
    session.mockResolvedValue({ user: { name: "Bob", email: "bob@example.org" } });
    const { POST } = await import("../../src/app/api/trackError/route");
    const small = { ...AREA_QUERY, area: { ...AREA_QUERY.area, geometry: { type: "Polygon", coordinates: [ring(200)] } } };
    const response = await POST(report(JSON.stringify({ errorType: "noResults", spotQuery: small })));
    expect(response.status).toBe(200);
    expect(inserted).toHaveLength(1);
    expect(inserted[0].userId).toMatch(/^[0-9a-f]{16}$/);
    expect(inserted[0].spotQuery).toMatchObject({ area: { geometry: { summarised: true, points: 200 } } });
  });

  it("counts the user's recent reports in the database and refuses at the limit", async () => {
    session.mockResolvedValue({ user: { name: "Cid", email: "cid@example.org" } });
    recentCount = 30;
    const { POST } = await import("../../src/app/api/trackError/route");
    const response = await POST(report(JSON.stringify({ errorType: "x" })));
    expect(response.status).toBe(429);
    expect(inserted).toHaveLength(0);
    expect(counted[0]).toMatchObject({ source: "client" });
    expect(counted[0].userId).toMatch(/^[0-9a-f]{16}$/);
  });
});
