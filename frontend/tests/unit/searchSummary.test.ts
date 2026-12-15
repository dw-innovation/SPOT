import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import SearchSummary from "@/components/QueryPanel/SearchSummary";
import { summaryOf } from "@/lib/searchSummary";

// The component reads three stores; a server render of a zustand store shows its initial state, so the stores are
// replaced by hooks over this state (the component's own code is what is under test).
const state = vi.hoisted(() => ({ spot: { nodes: [], edges: [], area: {} } as any, chat: null as any }));
vi.mock("@/stores/useSpotQueryStore", () => ({ default: (select: any) => select({ spotQuery: state.spot }) }));
vi.mock("@/stores/useChatStore", () => ({ default: (select: any) => select({ chatQuery: state.chat }) }));
vi.mock("@/stores/useResultsStore", () => ({ default: (select: any) => select({ sets: [] }) }));
vi.mock("@/stores/useGlobalStore", () => ({ default: (select: any) => select({ toggleDialog: () => {}, setDialogData: () => {} }) }));

// Invented queries. The summary box and summaryOf (read by the benchmark's conversation suite) say the same.
const nwr = (id: number, name: string) => ({ id, type: "nwr" as const, name, display_name: name, filters: [] });
const area = { type: "area" as const, value: "Bonn, Nordrhein-Westfalen, Deutschland" };

const shown = (spotQuery: any, chatQuery: any = null) => {
  state.spot = spotQuery;
  state.chat = chatQuery;
  return renderToStaticMarkup(createElement(SearchSummary)).replace(/<[^>]*>/g, "").replace(/\s+/g, "");
};
const clean = (text: string) => text.replace(/\s+/g, " ").trim();
// a pill is a separate element: only its spacing differs from the plain text
const bare = (text: string) => text.replace(/[()\s]/g, "");

describe("summaryOf is what the summary box shows", () => {
  it("one entity and a place", () => {
    const spotQuery = { area, nodes: [nwr(0, "cafe")], edges: [] };
    const summary = summaryOf({ spotQuery });
    expect(summary.pills).toEqual(["cafe"]);
    expect(summary.place).toBe("in Bonn");
    expect(clean(summary.text)).toBe("Searching for (cafe) in Bonn");
    expect(shown(spotQuery)).toBe(bare(summary.text));
  });

  it("a distance, a property and the map view", () => {
    const spotQuery = {
      area: { type: "bbox" as const, bbox: [0, 0, 1, 1] },
      nodes: [nwr(0, "restaurant"), nwr(1, "bus stop")],
      edges: [{ source: 0, target: 1, type: "distance" as const, value: "100 m" }],
    };
    const chatQuery = {
      area: { type: "bbox" as const },
      entities: [{ id: 0, name: "restaurant", type: "nwr", properties: [{ name: "cuisine", operator: "=", value: "italian" }] }],
      relations: [],
    };
    const summary = summaryOf({ spotQuery, chatQuery: chatQuery as any });
    expect(summary.pills).toEqual(["restaurant cuisine italian", "bus stop"]);
    expect(summary.place).toBe("in the current map view");
    expect(shown(spotQuery, chatQuery)).toBe(bare(summary.text));
  });

  it.each([
    [{ min_count: 2 }, "at least 2"],
    [{ max_count: 3 }, "at most 3"],
    [{ min_count: 2, max_count: 5 }, "2 to 5"],
  ])("a count within a distance (%j)", (count, words) => {
    const spotQuery = {
      area,
      nodes: [nwr(0, "park"), nwr(1, "bench")],
      edges: [{ source: 0, target: 1, type: "distance" as const, value: "50 m", ...count }],
    };
    const summary = summaryOf({ spotQuery });
    expect(clean(summary.text)).toBe(`Searching for (park) with ${words} (bench) within 50 m in Bonn`);
    expect(shown(spotQuery)).toBe(bare(summary.text));
  });

  it("no search, no text", () => {
    expect(summaryOf({ spotQuery: { area, nodes: [], edges: [] } }).text).toBe("");
  });
});
