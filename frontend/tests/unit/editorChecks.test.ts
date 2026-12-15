import { describe, expect, it } from "vitest";

import { findQueryProblems, NEW_GROUP, updateClusterSetting } from "@/lib/spotQuery";
import { SpotQuery } from "@/types/spotQuery";

const query = (): SpotQuery => ({
  area: { type: "area", value: "Bonn" },
  edges: [],
  nodes: [
    {
      id: 0,
      type: "nwr",
      name: "cafe",
      display_name: "cafes",
      filters: [{ key: "amenity", operator: "=", value: "cafe" }],
    },
    {
      id: 3,
      type: "cluster",
      name: "bench",
      display_name: "benches",
      minPoints: 3,
      maxDistance: "50 m",
      filters: [{ key: "amenity", operator: "=", value: "bench" }],
    },
  ],
});

describe("the editor checks the query before Apply", () => {
  it("finds nothing wrong in a good query", () => {
    expect(findQueryProblems(query())).toEqual([]);
  });

  it("finds an empty group, also a nested one", () => {
    const q = query();
    q.nodes[0].filters = [
      { and: [{ key: "amenity", operator: "=", value: "cafe" }, { or: [] }] },
      { and: [] },
    ];
    expect(findQueryProblems(q)).toEqual([
      "cafe: a group has no rules",
      "cafe: a group has no rules",
    ]);
  });

  it("finds a rule without key or value", () => {
    const q = query();
    q.nodes[0].filters = [{ and: [{ key: "", operator: "=", value: "" }] }];
    expect(findQueryProblems(q)).toEqual([
      "cafe: a rule has no OSM key",
      "cafe: a rule has no OSM value (***any*** for any value)",
    ]);
  });

  it("finds a cluster setting the query API would refuse", () => {
    const q = updateClusterSetting(
      updateClusterSetting(query(), 3, "minPoints", "0"),
      3,
      "maxDistance",
      "5 minutes"
    );
    expect(findQueryProblems(q)).toEqual([
      "bench: min. points must be a whole number of at least 1",
      "bench: max. distance must be a distance such as 50 m or 0.5 km",
    ]);
  });

  it("starts a new group with one rule to fill in", () => {
    expect(NEW_GROUP()).toEqual({ and: [{ key: "", operator: "=", value: "" }] });
  });
});

describe("the cluster fields change the query", () => {
  it("sets min. points as a whole number on the node with that id", () => {
    const q = updateClusterSetting(query(), 3, "minPoints", "5");
    expect(q.nodes[1]).toMatchObject({ minPoints: 5, maxDistance: "50 m" });
    expect(q.nodes[0]).toEqual(query().nodes[0]);
  });

  it("sets max. distance as written", () => {
    const q = updateClusterSetting(query(), 3, "maxDistance", "200 m");
    expect(q.nodes[1]).toMatchObject({ minPoints: 3, maxDistance: "200 m" });
  });

  it("leaves a node that is not a cluster alone", () => {
    expect(updateClusterSetting(query(), 0, "minPoints", "5")).toEqual(query());
  });
});
