import { describe, expect, it } from "vitest";

import { foundLine, summarizeResults, truncationLine } from "@/lib/results";

// The parts of a /run-spot-query answer the summary reads (invented counts).
const answer = (stats: Record<string, number>, cut: string[] = []) => ({
  sets: { distinct_sets: Object.keys(stats), stats },
  ...(cut.length
    ? {
        warnings: [
          {
            type: "maxNodesExceeded",
            sets: cut,
            message: `The following sets exceeded the maximum of 500 nodes and were truncated: ${cut.join(", ")}`,
          },
        ],
      }
    : {}),
});

describe("CAP-bug2: the panel says when results were cut at 500", () => {
  it("names the cut set and the limit", () => {
    const summary = summarizeResults(answer({ restaurant: 500, park: 12 }, ["restaurant"]));
    expect(summary.limit).toBe(500);
    expect(summary.sets.find((s) => s.name === "restaurant")?.truncated).toBe(true);
    expect(truncationLine(summary)).toMatch(/only the first 500 results of restaurant/);
    expect(foundLine(summary)).toBe("Found more than 500 restaurant and 12 park.");
  });

  it("says nothing about a cut when no set was cut", () => {
    const summary = summarizeResults(answer({ cafe: 109, pharmacy: 70 }));
    expect(truncationLine(summary)).toBeNull();
    expect(foundLine(summary)).toBe("Found 109 cafe and 70 pharmacy.");
    expect(summary.total).toBe(179);
  });

  it("reads an answer without stats or warnings", () => {
    const summary = summarizeResults({});
    expect(summary).toEqual({ sets: [], total: 0, limit: null });
    expect(foundLine(summary)).toBeNull();
  });

  it("ignores other warnings and takes the limit from the counts when the message has none", () => {
    const summary = summarizeResults({
      sets: { stats: { bench: 1000 } },
      warnings: [{ type: "somethingElse" }, { type: "maxNodesExceeded", sets: ["bench"] }],
    });
    expect(summary.limit).toBe(1000);
    expect(truncationLine(summary)).toMatch(/first 1,000 results of bench/);
  });
});
