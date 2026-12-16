import { describe, expect, it } from "vitest";

import { syncChatQuery } from "@/lib/chat";
import { SpotQuery } from "@/types/spotQuery";

describe("'A or B' is one node", () => {
  it("the alternatives survive an edit of the panel", () => {
    const spot: SpotQuery = {
      area: { type: "area", value: "Bonn" },
      nodes: [
        { id: 0, name: "cafe", display_name: "cafes", type: "nwr", filters: [] },
      ],
      edges: [],
    };
    const sent = syncChatQuery(
      {
        area: { type: "area", value: "Bonn" },
        entities: [{ id: 0, name: "cafe", alternatives: ["bar"] }],
      },
      spot
    );
    expect(sent.entities[0].alternatives).toEqual(["bar"]);
  });
});

describe("a relation that meets or crosses", () => {
  it("survives an edit of the panel without a value", () => {
    const chatQuery = {
      area: { type: "area" as const, value: "Ghent" },
      entities: [
        { id: 0, name: "street" },
        { id: 1, name: "river" },
      ],
      relations: [{ source: 0, target: 1, type: "intersects" }],
    };
    const query: SpotQuery = {
      area: { type: "area", value: "Ghent" },
      nodes: [
        { id: 0, name: "street", display_name: "streets", type: "nwr", filters: [] },
        { id: 1, name: "river", display_name: "rivers", type: "nwr", filters: [] },
      ],
      edges: [{ source: 0, target: 1, type: "intersects" }],
    };
    const again = syncChatQuery(chatQuery, query);
    expect(again.relations).toEqual([{ source: 0, target: 1, type: "intersects" }]);
  });
});
