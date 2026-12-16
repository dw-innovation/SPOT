import { afterEach, describe, expect, it, vi } from "vitest";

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

// The route's own limit (/api/saveSession refuses a body over 1 MB with a 413 and stores nothing; a normal session gets
// the TTL index of SESSION_TTL_DAYS) is in the one API now: api/tests/test_web.py runs these cases against it.
