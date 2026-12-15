import { afterEach, describe, expect, it, vi } from "vitest";

import { syncChatQuery } from "@/lib/chat";
import { chatQueryToSpotQuery } from "@/lib/chatQuery.server";
import { ChatQuery } from "@/types/chatQuery";

const index: Record<string, unknown> = {
  hotel: [{ imr: [{ key: "tourism", operator: "=", value: "hotel" }] }],
  nightclub: [{ imr: [{ key: "amenity", operator: "=", value: "nightclub" }] }],
  park: [{ imr: [{ key: "leisure", operator: "=", value: "park" }] }],
};

const stubTagSearch = () =>
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const word = new URL(url).searchParams.get("word") ?? "";
      return new Response(JSON.stringify(index[word] ?? []), { status: 200 });
    })
  );

describe("the finer terms", () => {
  afterEach(() => vi.unstubAllGlobals());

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

  it("passes a part of the area, a size and a top to the IMR", async () => {
    stubTagSearch();
    const query = await chatQueryToSpotQuery(chat);
    expect(query.area).toEqual({ type: "area", value: "Ibiza", part: "north" });
    expect(query.nodes[0].size).toEqual({ min_area: "1 ha" });
    expect(query.nodes[0].top).toEqual({ n: 3, by: "area" });
    expect(query.nodes[1].size).toBeUndefined();
    expect(query.edges).toEqual([
      { source: 0, target: 1, type: "distance", value: "250 m", negate: true },
    ]);
  });

  it("keeps them through an edit of the panel", async () => {
    stubTagSearch();
    const query = await chatQueryToSpotQuery(chat);
    const again = syncChatQuery(chat, query);
    expect(again.area).toEqual(chat.area);
    expect(again.entities[0].size).toEqual({ min_area: "1 ha" });
    expect(again.entities[0].top).toEqual({ n: 3, by: "area" });
    expect(again.relations).toEqual([
      { source: 0, target: 1, type: "distance", value: "250 m", negate: true },
    ]);
  });

  it("keeps a direction, a minimum distance and counts", async () => {
    stubTagSearch();
    const relations = [
      {
        source: 0,
        target: 1,
        type: "distance",
        value: "500 m",
        direction: "west" as const,
        min_value: "100 m",
        min_count: 2,
        max_count: 4,
      },
    ];
    const withOptions: ChatQuery = { ...chat, relations };
    const query = await chatQueryToSpotQuery(withOptions);
    expect(syncChatQuery(withOptions, query).relations).toEqual(relations);
  });

  it("an entity without them is as before", async () => {
    stubTagSearch();
    const plain: ChatQuery = {
      area: { type: "area", value: "Bonn" },
      entities: [{ id: 0, name: "park" }],
    };
    const query = await chatQueryToSpotQuery(plain);
    expect(query.area).toEqual({ type: "area", value: "Bonn" });
    expect("size" in query.nodes[0]).toBe(false);
    expect("top" in query.nodes[0]).toBe(false);
  });
});
