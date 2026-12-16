import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth", () => ({ authOptions: {} }));
const session = vi.hoisted(() => ({ value: { user: { name: "Ann" } } as unknown }));
vi.mock("next-auth", () => ({ getServerSession: vi.fn(async () => session.value) }));

import { fetchAreas } from "@/lib/apiServices";
import { lookupAreas, MIN_GAP_MS, resetAreaLookupForTests, USER_AGENT } from "@/lib/areaLookup.server";

import { GET } from "../../src/app/api/areas/route";

const PLACE = [{ osm_id: 1, display_name: "Bonn, Germany", geojson: { type: "Polygon", coordinates: [] } }];

describe("area lookups go through the app's server", () => {
  let calls: { url: string; headers: Record<string, string> }[];
  beforeEach(() => {
    resetAreaLookupForTests();
    session.value = { user: { name: "Ann" } };
    calls = [];
    vi.stubEnv("NOMINATIM_API", "http://nominatim.example/search");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit = {}) => {
        calls.push({ url: String(url), headers: Object.fromEntries(new Headers(init.headers).entries()) });
        return Response.json(PLACE);
      })
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("the browser asks the app, never Nominatim", async () => {
    await fetchAreas("Bonn", 0);
    expect(calls[0].url).toBe("/api/areas?q=Bonn");
  });

  it("identifies itself, asks for outlines and caches each name", async () => {
    expect(await lookupAreas("Bonn")).toEqual(PLACE);
    expect(await lookupAreas(" bonn ")).toEqual(PLACE);
    expect(calls).toHaveLength(1);
    const url = new URL(calls[0].url);
    expect(url.origin + url.pathname).toBe("http://nominatim.example/search");
    expect(url.searchParams.get("polygon_geojson")).toBe("1");
    expect(calls[0].headers["user-agent"]).toBe(USER_AGENT);
  });

  it("waits a second between two calls to Nominatim", async () => {
    let clock = 10_000;
    const waits: number[] = [];
    const sleep = async (ms: number) => {
      waits.push(ms);
      clock += ms;
    };
    await lookupAreas("Bonn", { now: () => clock, sleep });
    await lookupAreas("Köln", { now: () => clock, sleep });
    expect(waits).toEqual([MIN_GAP_MS]);
  });

  it("answers signed-in users only, and refuses an empty or very long name", async () => {
    const get = (q: string) => GET(new NextRequest(`http://spot.example/api/areas?q=${encodeURIComponent(q)}`));
    expect((await get("Bonn")).status).toBe(200);
    expect((await get("")).status).toBe(400);
    expect((await get("x".repeat(301))).status).toBe(400);
    session.value = null;
    expect((await get("Bonn")).status).toBe(401);
  });
});

describe("36a-geocoder: GEOCODER=nominatim answers /api/geocode from Nominatim, as MapTiler's features", () => {
  const HITS = [
    { osm_type: "relation", osm_id: 62578, lat: "50.7358", lon: "7.1", boundingbox: ["50.63", "50.80", "7.0", "7.2"], display_name: "Bonn, North Rhine-Westphalia, Germany", name: "Bonn", type: "city", importance: 0.7 },
    { osm_type: "node", osm_id: 3, lat: "x", lon: "7", boundingbox: ["1", "2", "3", "4"], display_name: "broken" },
  ];
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("returns the box, centre and name of each hit, drops a hit without numbers, asks without outlines", async () => {
    resetAreaLookupForTests();
    vi.stubEnv("NOMINATIM_API", "http://nominatim.example/search");
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => (calls.push(String(url)), Response.json(HITS))));
    const { lookupPlaces } = await import("@/lib/areaLookup.server");
    const features = await lookupPlaces("Bonn");
    expect(features).toHaveLength(1);
    expect(features[0]).toMatchObject({ bbox: [7.0, 50.63, 7.2, 50.8], center: [7.1, 50.7358], text: "Bonn" });
    expect(new URL(calls[0]).searchParams.get("polygon_geojson")).toBeNull();
    await lookupPlaces(" bonn ");
    expect(calls).toHaveLength(1);
  });

  it("the route uses Nominatim only with GEOCODER=nominatim and says 503 when no geocoder is set", async () => {
    resetAreaLookupForTests();
    const { GET: geocode } = await import("../../src/app/api/geocode/route");
    vi.stubEnv("GEOCODER", "nominatim");
    vi.stubEnv("NOMINATIM_API", "");
    vi.stubEnv("NEXT_PUBLIC_NOMINATIM_API", "");
    const response = await geocode(new NextRequest("http://x/api/geocode?address=Bonn"));
    expect(response.status).toBe(503);
  });
});
