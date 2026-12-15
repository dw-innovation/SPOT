import { describe, expect, it } from "vitest";

import { boxShape, searchAreaShape } from "@/lib/searchArea";
import { setResults } from "@/lib/utils";
import useResultsStore from "@/stores/useResultsStore";
import { SpotQuery } from "@/types/spotQuery";

const OUTLINE = {
  type: "Polygon" as const,
  coordinates: [
    [
      [7.0, 50.6],
      [7.2, 50.6],
      [7.2, 50.8],
      [7.0, 50.6],
    ],
  ],
};

// What the query API answers with RESPONSE_AREA=summary: no outline.
const SUMMARY = { type: "area", value: "Bonn", center: [7.1, 50.7], bbox: [7.0, 50.6, 7.2, 50.8] };

const answer = (area: unknown) => ({
  results: { type: "FeatureCollection", features: [] },
  sets: { distinct_sets: ["cafe"], stats: { cafe: 0 } },
  spots: [],
  warnings: [],
  area,
});

const ring = (shape: unknown) =>
  (shape as { geometry: { coordinates: number[][][] } }).geometry.coordinates[0];

describe("the map draws the search area from the frontend's own outline", () => {
  it("draws the outline the search was sent with, also when the answer has none", () => {
    const sent: SpotQuery["area"] = { type: "area", value: "Bonn, Germany", geometry: OUTLINE };
    expect(searchAreaShape(sent, SUMMARY)).toEqual(OUTLINE);
    expect(searchAreaShape(sent, { type: "area", geometry: "{}" })).toEqual(OUTLINE);
  });

  it("draws the box the search was sent with", () => {
    expect(ring(searchAreaShape({ type: "bbox", bbox: [7, 50, 7.5, 50.5] }, undefined))).toEqual([
      [7, 50],
      [7.5, 50],
      [7.5, 50.5],
      [7, 50.5],
      [7, 50],
    ]);
  });

  it("draws a box across the date line eastwards past 180", () => {
    expect(ring(boxShape([170, -20, -170, -10]))[1]).toEqual([190, -20]);
  });

  it("falls back to the answer: the full echo or the summary's bounds", () => {
    expect(searchAreaShape(undefined, { type: "area", geometry: JSON.stringify(OUTLINE) })).toEqual(
      OUTLINE
    );
    expect(ring(searchAreaShape({ type: "area", value: "Bonn" }, SUMMARY))[2]).toEqual([7.2, 50.8]);
    expect(ring(searchAreaShape(undefined, { type: "bbox", bbox: [1, 2, 3, 4] }))[0]).toEqual([1, 2]);
    expect(searchAreaShape(undefined, undefined)).toBeNull();
    expect(searchAreaShape({ type: "bbox", bbox: [] }, { type: "bbox" })).toBeNull();
  });

  it("setResults takes a summary answer and keeps the sent outline", () => {
    const sent: SpotQuery["area"] = { type: "area", value: "Bonn, Germany", geometry: OUTLINE };
    setResults(answer(SUMMARY), sent);
    expect(useResultsStore.getState().searchArea).toEqual(OUTLINE);
  });
});
