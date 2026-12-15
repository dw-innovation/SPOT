import type { FeatureCollection } from "geojson";
import { describe, expect, it } from "vitest";

import { cleanGeoJSON } from "@/lib/utils";

const results = (): FeatureCollection => ({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      geometry: { type: "Point", coordinates: [7.1, 50.7] },
      properties: {
        name: "Cafe Rheinblick",
        center: [7.1, 50.7],
        primary_osm_ids: ["n1"],
        primitive_type: "node",
        set_name: "cafe",
        osm_ids: ["n1"],
      },
    },
  ],
});

describe("a download does not change the live results", () => {
  it("leaves the results on the map as they were", () => {
    const live = results();
    cleanGeoJSON(live);
    expect(live).toEqual(results());
  });

  it("drops the internal properties from the copy it returns", () => {
    const cleaned = cleanGeoJSON(results());
    expect(cleaned.features[0].properties).toEqual({
      name: "Cafe Rheinblick",
      osm_ids: ["n1"],
    });
  });
});
