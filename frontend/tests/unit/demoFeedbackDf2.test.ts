import { readFileSync } from "node:fs";
import path from "node:path";

import { beforeEach, describe, expect, it } from "vitest";

import { clearLastSearch, mergeChatTurn, syncChatQuery } from "@/lib/chat";
import useChatStore from "@/stores/useChatStore";
import useMapStore from "@/stores/useMapStore";
import useResultsStore from "@/stores/useResultsStore";
import { ChatQuery } from "@/types/chatQuery";
import { SpotQuery } from "@/types/spotQuery";

// The user's test of the demo, 30 Nov 2026: a new request replaces the old search on the screen.

const source = (file: string) => readFileSync(path.join(__dirname, "..", "..", "src", file), "utf8");

const node = (id: number, name: string) => ({
  id,
  type: "nwr" as const,
  name,
  display_name: `${name}s`,
  filters: [{ key: "amenity", operator: "=" as const, value: name }],
});

beforeEach(() => {
  useChatStore.getState().reset();
  useMapStore.getState().setFocusPoint(null);
  useResultsStore.getState().clearGeoJSON();
});

describe("a new request replaces the old search on the screen", () => {
  it("clears the old search's no-result line, its results and the marker", () => {
    useChatStore.getState().setNotice("No results in the search area.");
    useMapStore.getState().setFocusPoint({ point: [50.9, 6.9], label: "50.9, 6.9" });
    useResultsStore.setState({ summary: { total: 0 } as never });
    clearLastSearch();
    expect(useChatStore.getState().notice).toBeNull();
    expect(useMapStore.getState().focusPoint).toBeNull();
    expect(useResultsStore.getState().summary).toBeNull();
  });

  it("the chat's new query replaces entities, area and relations (the demo's turn)", () => {
    // turn 1 of the demo: a 10 m circle with an invented "place", searched, nothing found
    const current: SpotQuery = {
      area: { type: "circle", value: "50.935173, 6.953101", radius: "10 m", center: [6.953101, 50.935173] },
      nodes: [node(0, "place")],
      edges: [],
    };
    const chatQuery: ChatQuery = {
      area: { type: "circle", value: "50.935173, 6.953101", radius: "10 m" },
      entities: [{ id: 0, name: "place", type: "nwr" }],
    };
    const sent = syncChatQuery(chatQuery, current);
    // turn 2: a new search
    const received: ChatQuery = {
      area: { type: "area", value: "Cologne" },
      entities: [
        { id: 0, name: "bar", type: "nwr" },
        { id: 1, name: "cafe", type: "nwr" },
        { id: 2, name: "river", type: "nwr" },
      ],
      relations: [
        { source: 0, target: 2, type: "distance", value: "200 m" },
        { source: 1, target: 2, type: "distance", value: "200 m" },
      ],
    };
    const imr: SpotQuery = {
      area: { type: "area", value: "Cologne" },
      nodes: [node(0, "bar"), node(1, "cafe"), node(2, "river")],
      edges: received.relations!.map((r) => ({ ...r, type: "distance" as const, value: r.value! })),
    };
    const { spotQuery, areaChanged } = mergeChatTurn({ current, sent, received, imr });
    expect(areaChanged).toBe(true);
    expect(spotQuery.area).toEqual({ type: "area", value: "Cologne" });
    expect(spotQuery.nodes.map((n) => n.name)).toEqual(["bar", "cafe", "river"]);
    expect(spotQuery.edges).toHaveLength(2);
  });

  it("a follow-up keeps the area and the untouched entities", () => {
    const current: SpotQuery = {
      area: { type: "area", value: "Köln, Germany", geometry: { type: "Polygon", coordinates: [[[6.8, 50.8], [7.1, 50.8], [7.1, 51], [6.8, 50.8]]] } },
      nodes: [node(0, "bar"), node(1, "cafe")],
      edges: [],
    };
    const chatQuery: ChatQuery = {
      area: { type: "area", value: "Cologne" },
      entities: [{ id: 0, name: "bar", type: "nwr" }, { id: 1, name: "cafe", type: "nwr" }],
    };
    const sent = syncChatQuery(chatQuery, current);
    const received: ChatQuery = {
      ...chatQuery,
      entities: [{ id: 0, name: "bar", type: "nwr", properties: [{ name: "outdoor seating" }] }, chatQuery.entities[1]],
    };
    const imr: SpotQuery = { area: { type: "area", value: "Cologne" }, nodes: [node(0, "bar"), node(1, "cafe")], edges: [] };
    const { spotQuery, areaChanged } = mergeChatTurn({ current, sent, received, imr });
    expect(areaChanged).toBe(false);
    expect(spotQuery.area).toBe(current.area);
    expect(spotQuery.nodes[1]).toBe(current.nodes[1]);
  });

  it("the chat panel clears the old search before it shows a changed one, and on a new chat", () => {
    const panel = source("components/QueryPanel/ChatPanel.tsx");
    expect(panel).toMatch(
      /clearLastSearch\(\);\s*setChat\(data\.history, data\.query, null, data\.model, data\.image_objects, data\.image_status\);\s*setSpotQuery\(spotQuery\);/
    );
    // A new chat clears it through startNewChat (searchControl.test.ts).
    expect(panel).toMatch(/const startOver = \(\) => \{[^}]*startNewChat\(queryClient\);/);
    expect(source("lib/searchControl.ts")).toMatch(/startNewChat = [\s\S]*clearLastSearch\(\);/);
  });
});
