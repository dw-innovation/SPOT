import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/apiErrors";
import { cleanSearchResult, searchErrorOf, searchResultOf } from "@/lib/chatResult";

// Invented answers of /run-spot-query.
const feature = (set: string, tags: Record<string, string>) => ({
  properties: { set_name: set, tags },
});

describe("what the chat gets back about a search", () => {
  it("counts, a cut and examples with name and address", () => {
    const result = searchResultOf({
      results: {
        features: [
          feature("cafe", { name: "Cafe Test", "addr:street": "Teststrasse", "addr:housenumber": "4", "addr:city": "Testburg" }),
          feature("cafe", { amenity: "cafe" }),
          feature("cafe", { name: "Bar Zwei" }),
        ],
      },
      sets: { distinct_sets: ["cafe"], stats: { cafe: 500 } },
      warnings: [{ type: "maxNodesExceeded", sets: ["cafe"], message: "exceeded the maximum of 500 nodes" }],
      counted: { areaKm2: 9000.4, counts: { cafe: 480 } },
    });
    expect(result.status).toBe("truncated");
    expect(result.total).toBe(500);
    expect(result.limit).toBe(500);
    expect(result.areaKm2).toBe(9000.4);
    expect(result.counts).toEqual({ cafe: 480 });
    expect(result.examples).toEqual([
      { set: "cafe", label: "Cafe Test, Teststrasse 4, Testburg" },
      { set: "cafe", label: "Bar Zwei" },
    ]);
  });

  it("an empty answer is 'empty', never 'found'", () => {
    const result = searchResultOf({ results: { features: [] }, sets: { distinct_sets: [], stats: {} } });
    expect(result.status).toBe("empty");
    expect(result.total).toBe(0);
  });

  it("a refused large area keeps the service's counts in the detail", () => {
    const error = new ApiError({ errorType: "areaExceedsLimit", detail: "cafe has more than 10,000 objects", status: 422 });
    const result = searchErrorOf(error);
    expect(result.status).toBe("refused");
    expect(result.detail).toContain("more than 10,000");
    expect(searchErrorOf(new Error("x")).status).toBe("error");
  });

  it("the route passes on only the known, bounded fields", () => {
    expect(cleanSearchResult({ status: "bad" })).toBeUndefined();
    expect(cleanSearchResult("x")).toBeUndefined();
    const cleaned = cleanSearchResult({
      status: "found",
      total: 3.7,
      secret: "x",
      examples: Array.from({ length: 9 }, (_, i) => ({ label: `Place ${i}`, extra: 1 })),
      detail: "d".repeat(900),
    });
    expect(cleaned?.total).toBe(3);
    expect(cleaned?.examples).toHaveLength(5);
    expect(cleaned?.detail).toHaveLength(400);
    expect(JSON.stringify(cleaned)).not.toContain("secret");
  });
});
