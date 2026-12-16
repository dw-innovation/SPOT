import { describe, expect, it } from "vitest";

import { syncChatQuery } from "@/lib/chat";
import { ChatQuery } from "@/types/chatQuery";
import { SpotQuery } from "@/types/spotQuery";

// The conversion chat -> imr.v2 is in the one API now (api/tests); what stays here is the way back, after an edit of
// the panel. The imr.v2 query is written out as the conversion makes it.
describe("the finer terms", () => {
  const chat: ChatQuery = {
    area: { type: "area", value: "Ibiza", part: "north" },
    entities: [
      { id: 0, name: "hotel", size: { min_area: "1 ha" }, top: { n: 3, by: "area" } },
      { id: 1, name: "nightclub" },
    ],
    relations: [
      { source: 0, target: 1, type: "distance", value: "250 m", negate: true },
    ],
  };

  const spot = (edges: SpotQuery["edges"]): SpotQuery => ({
    area: { type: "area", value: "Ibiza", part: "north" },
    nodes: [
      {
        id: 0,
        name: "hotel",
        display_name: "hotels",
        type: "nwr",
        filters: [],
        size: { min_area: "1 ha" },
        top: { n: 3, by: "area" },
      },
      { id: 1, name: "nightclub", display_name: "nightclubs", type: "nwr", filters: [] },
    ],
    edges,
  });

  it("keeps them through an edit of the panel", () => {
    const again = syncChatQuery(
      chat,
      spot([{ source: 0, target: 1, type: "distance", value: "250 m", negate: true }])
    );
    expect(again.area).toEqual(chat.area);
    expect(again.entities[0].size).toEqual({ min_area: "1 ha" });
    expect(again.entities[0].top).toEqual({ n: 3, by: "area" });
    expect(again.relations).toEqual([
      { source: 0, target: 1, type: "distance", value: "250 m", negate: true },
    ]);
  });

  it("keeps a direction, a minimum distance and counts", () => {
    const relations = [
      {
        source: 0,
        target: 1,
        type: "distance" as const,
        value: "500 m",
        direction: "west" as const,
        min_value: "100 m",
        min_count: 2,
        max_count: 4,
      },
    ];
    const withOptions: ChatQuery = { ...chat, relations };
    expect(syncChatQuery(withOptions, spot(relations)).relations).toEqual(relations);
  });
});
