import { afterEach, describe, expect, it, vi } from "vitest";

import { syncChatQuery } from "@/lib/chat";
import { chatQueryToSpotQuery } from "@/lib/chatQuery.server";
import { SpotQuery } from "@/types/spotQuery";

const index: Record<string, unknown> = {
  cafe: [{ imr: [{ or: [{ key: "amenity", operator: "=", value: "cafe" }] }] }],
  bar: [{ imr: [{ key: "amenity", operator: "=", value: "bar" }] }],
  pub: [
    {
      imr: [
        { key: "amenity", operator: "=", value: "pub" },
        { key: "drink", operator: "=", value: "beer" },
      ],
    },
  ],
  street: [{ imr: [{ key: "highway", operator: "=", value: "residential" }] }],
  river: [{ imr: [{ key: "waterway", operator: "=", value: "river" }] }],
};

const stubTagSearch = () =>
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const word = new URL(url).searchParams.get("word") ?? "";
      return new Response(JSON.stringify(index[word] ?? []), { status: 200 });
    })
  );

describe("'A or B' is one node", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("joins the filters of each name in one 'or'", async () => {
    stubTagSearch();
    const query = await chatQueryToSpotQuery({
      area: { type: "area", value: "Bonn" },
      entities: [{ id: 0, name: "cafe", alternatives: ["bar", "pub"] }],
    });
    expect(query.nodes).toHaveLength(1);
    expect(query.nodes[0].display_name).toBe("cafes or bars or pubs");
    expect(query.nodes[0].filters).toEqual([
      {
        or: [
          { or: [{ key: "amenity", operator: "=", value: "cafe" }] },
          { key: "amenity", operator: "=", value: "bar" },
          {
            and: [
              { key: "amenity", operator: "=", value: "pub" },
              { key: "drink", operator: "=", value: "beer" },
            ],
          },
        ],
      },
    ]);
  });

  it("an entity without alternatives is as before", async () => {
    stubTagSearch();
    const query = await chatQueryToSpotQuery({
      area: { type: "area", value: "Bonn" },
      entities: [{ id: 0, name: "bar" }],
    });
    expect(query.nodes[0].filters).toEqual([
      { and: [{ key: "amenity", operator: "=", value: "bar" }] },
    ]);
    expect(query.nodes[0].display_name).toBe("bars");
  });

  it("a name the tag search lacks is an error that names it", async () => {
    stubTagSearch();
    await expect(
      chatQueryToSpotQuery({
        area: { type: "area", value: "Bonn" },
        entities: [{ id: 0, name: "cafe", alternatives: ["spaceport"] }],
      })
    ).rejects.toThrow(/spaceport/);
  });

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
  afterEach(() => vi.unstubAllGlobals());

  it("goes through the conversion and back without a value", async () => {
    stubTagSearch();
    const chatQuery = {
      area: { type: "area" as const, value: "Ghent" },
      entities: [
        { id: 0, name: "street" },
        { id: 1, name: "river" },
      ],
      relations: [{ source: 0, target: 1, type: "intersects" }],
    };
    const query = await chatQueryToSpotQuery(chatQuery);
    expect(query.edges).toEqual([{ source: 0, target: 1, type: "intersects" }]);
    const again = syncChatQuery(chatQuery, query);
    expect(again.relations).toEqual([{ source: 0, target: 1, type: "intersects" }]);
  });
});
