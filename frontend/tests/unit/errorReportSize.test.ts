import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const inserted: { collection: string; doc: Record<string, unknown> }[] = [];
const ttl: { collection: string; options?: Record<string, unknown> }[] = [];
vi.mock("@/lib/mongoClient", () => ({
  default: async () => ({
    db: () => ({
      collection: (collection: string) => ({
        createIndexes: async () => [],
        createIndex: async (_key: unknown, options?: Record<string, unknown>) => {
          ttl.push({ collection, options });
          return "ok";
        },
        insertOne: async (doc: Record<string, unknown>) => {
          inserted.push({ collection, doc });
          return { acknowledged: true };
        },
      }),
    }),
  }),
}));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
vi.mock("next-auth", () => ({
  getServerSession: vi.fn(async () => ({ user: { name: "Ann", email: "ann@example.org" } })),
}));

import { resetIndexesForTests } from "@/lib/db";
import useGlobalStore from "@/stores/useGlobalStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

const ring = (n: number): number[][] => Array.from({ length: n }, (_, i) => [7 + i / 1e6, 50.7 + i / 1e6]);

describe("an error with a large area still reaches the error records", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the area as a box and a hash, under the 16 KB of /api/trackError", async () => {
    const bodies: Record<string, string> = {};
    vi.stubGlobal("window", { location: { origin: "https://spot.example", pathname: "/" } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        bodies[url] = String(init.body);
        return new Response(JSON.stringify({ status: "success", id: "s1" }), { status: 200 });
      })
    );
    useSpotQueryStore.setState({
      naturalLanguageSentence: "cafes in a large region",
      spotQuery: {
        area: { type: "area", value: "Region", geometry: { type: "Polygon", coordinates: [ring(30_000)] } },
        edges: [],
        nodes: [],
      } as never,
    });
    await useGlobalStore.getState().setError("noResults");
    const sent = bodies["/api/trackError"];
    expect(sent.length).toBeLessThan(16 * 1024);
    expect(JSON.parse(sent).spotQuery.area).toMatchObject({
      value: "Region",
      geometry: { summarised: true, points: 30_000 },
    });
  });
});

const save = (body: string) =>
  new NextRequest("http://spot.example/api/saveSession", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
  });

describe("sessions have a size limit and can expire", () => {
  beforeEach(() => {
    inserted.length = 0;
    ttl.length = 0;
    resetIndexesForTests();
  });
  afterEach(() => vi.unstubAllEnvs());

  it("refuses a session body over 1 MB with a 413 and stores nothing", async () => {
    const { POST } = await import("../../src/app/api/saveSession/route");
    const response = await POST(save(JSON.stringify({ data: { big: "x".repeat(1_100_000) } })));
    expect(response.status).toBe(413);
    expect((await response.json()).errorType).toBe("payloadTooLarge");
    expect(inserted).toHaveLength(0);
  });

  it("stores a normal session, with a TTL index on sessions.date when SESSION_TTL_DAYS is set", async () => {
    vi.stubEnv("SESSION_TTL_DAYS", "180");
    const { POST } = await import("../../src/app/api/saveSession/route");
    const response = await POST(save(JSON.stringify({ data: { useSpotQueryStore: {} } })));
    expect(response.status).toBe(200);
    expect(inserted.map((i) => i.collection)).toEqual(["sessions"]);
    expect(ttl).toContainEqual({
      collection: "sessions",
      options: { name: "date_ttl", expireAfterSeconds: 180 * 86_400 },
    });
  });
});
