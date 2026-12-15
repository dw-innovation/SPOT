import { afterEach, describe, expect, it, vi } from "vitest";

import { chatQueryToSpotQuery, colourValues } from "@/lib/chatQuery.server";

const GRAY = [
  "lightgrey",
  "grey",
  "light_gray",
  "gray",
  "darkgrey",
  "#999999",
];

describe("the chat conversion reads colours as the tag search does", () => {
  afterEach(() => vi.unstubAllGlobals());

  it.each(["grey", "Grey", "gray", " GREY ", "light grey", "dark-grey", "Dark_Grey"])(
    "%s finds the gray bundle",
    (colour) => {
      expect(colourValues(colour)).toEqual(expect.arrayContaining(GRAY));
    }
  );

  it("falls back to the last word of a shade", () => {
    expect(colourValues("dark blue")).toEqual(["blue", "#3399FF"]);
    expect(colourValues("pale grey")).toEqual(expect.arrayContaining(GRAY));
  });

  it("searches a colour no bundle knows as written, in lower case", () => {
    expect(colourValues("Turquoise")).toEqual(["turquoise"]);
    expect(colourValues("dark turquoise")).toEqual(["dark turquoise"]);
  });

  it("a grey roof becomes the gray values, not only 'grey'", async () => {
    const index: Record<string, unknown> = {
      building: [{ imr: [{ or: [{ key: "building", operator: "=", value: "***any***" }] }] }],
      "roof color": [
        {
          imr: [
            {
              or: [
                { key: "roof:colour", operator: "=", value: "***example***" },
                { key: "building:roof:colour", operator: "=", value: "***example***" },
              ],
            },
          ],
        },
      ],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const word = new URL(url).searchParams.get("word") ?? "";
        return new Response(JSON.stringify(index[word] ?? []), { status: 200 });
      })
    );
    const query = await chatQueryToSpotQuery({
      area: { type: "area", value: "Bonn" },
      entities: [
        {
          id: 0,
          name: "building",
          properties: [{ name: "roof color", operator: "=", value: "grey" }],
        },
      ],
    });
    const [block] = query.nodes[0].filters as { and: { or?: { value: string }[] }[] }[];
    const values = new Set(block.and[1].or!.map((leaf) => leaf.value));
    expect(values.has("gray")).toBe(true);
    expect(values.has("lightgrey")).toBe(true);
    expect(values.size).toBeGreaterThan(1);
  });
});
