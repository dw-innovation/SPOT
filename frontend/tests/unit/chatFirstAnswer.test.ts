import { describe, expect, it } from "vitest";

import { firstAnswerStep, mergeChatTurn, syncChatQuery } from "@/lib/chat";
import { ChatQuery } from "@/types/chatQuery";
import { SpotQuery } from "@/types/spotQuery";

const BONN_OUTLINE = {
  type: "Polygon" as const,
  coordinates: [[[7.0, 50.6], [7.2, 50.6], [7.2, 50.8], [7.0, 50.6]]],
};

const cafe = {
  id: 0,
  type: "nwr" as const,
  name: "cafe",
  display_name: "cafes",
  filters: [{ key: "amenity", operator: "=" as const, value: "cafe" }],
};

describe("an empty first chat answer starts the chat without a search", () => {
  it("tells the three answers apart", () => {
    const empty = { area: { type: "bbox", bbox: [] }, nodes: [], edges: [] };
    expect(firstAnswerStep({ imr: empty, history: [{ role: "assistant", content: "Where?" }] })).toBe(
      "chatOnly"
    );
    expect(firstAnswerStep({ imr: empty })).toBe("nothingToSearch");
    expect(firstAnswerStep({ imr: { ...empty, nodes: [cafe] }, history: [] })).toBe("search");
    expect(firstAnswerStep({ imr: { ...empty, nodes: [cafe] } })).toBe("search");
  });

  it("the next message searches its area: the named area is picked", () => {
    // First turn: "something nice in Bonn" -> a question back, no entities.
    const firstChat: ChatQuery = { area: { type: "area", value: "Bonn" }, entities: [] };
    const firstImr: SpotQuery = { area: { type: "area", value: "Bonn" }, nodes: [], edges: [] };
    const sent = syncChatQuery(firstChat, firstImr);
    expect(sent.entities).toEqual([]);

    // Second turn: "cafes" -> a search, same area as before.
    const received: ChatQuery = {
      area: { type: "area", value: "Bonn" },
      entities: [{ id: 0, name: "cafe", type: "nwr" }],
    };
    const imr: SpotQuery = { area: { type: "area", value: "Bonn" }, nodes: [cafe], edges: [] };
    const { spotQuery, areaChanged } = mergeChatTurn({ current: firstImr, sent, received, imr });
    // The area was never picked: the panel goes to the area step instead of
    // running a search of "Bonn" without an outline.
    expect(areaChanged).toBe(true);
    expect(spotQuery.area).toEqual({ type: "area", value: "Bonn" });
    expect(spotQuery.nodes).toEqual([cafe]);
  });

  it("the next message searches its area: a map view takes the view's box", () => {
    const firstChat: ChatQuery = { area: { type: "bbox" }, entities: [] };
    const firstImr: SpotQuery = { area: { type: "bbox", bbox: [] }, nodes: [], edges: [] };
    const sent = syncChatQuery(firstChat, firstImr);
    const received: ChatQuery = { area: { type: "bbox" }, entities: [{ id: 0, name: "cafe" }] };
    const imr: SpotQuery = { area: { type: "bbox", bbox: [] }, nodes: [cafe], edges: [] };
    expect(mergeChatTurn({ current: firstImr, sent, received, imr }).areaChanged).toBe(true);
  });

  it("a search with a picked area keeps it, as before", () => {
    const current: SpotQuery = {
      area: { type: "area", value: "Bonn, Germany", geometry: BONN_OUTLINE },
      nodes: [cafe],
      edges: [],
    };
    const chat: ChatQuery = {
      area: { type: "area", value: "Bonn" },
      entities: [{ id: 0, name: "cafe", type: "nwr" }],
    };
    const imr: SpotQuery = { area: { type: "area", value: "Bonn" }, nodes: [cafe], edges: [] };
    const merged = mergeChatTurn({ current, sent: chat, received: chat, imr });
    expect(merged.areaChanged).toBe(false);
    expect(merged.spotQuery.area).toBe(current.area);

    const box: SpotQuery = { area: { type: "bbox", bbox: [7, 50, 7.1, 50.1] }, nodes: [cafe], edges: [] };
    const view: ChatQuery = { area: { type: "bbox" }, entities: chat.entities };
    expect(mergeChatTurn({ current: box, sent: view, received: view, imr }).areaChanged).toBe(false);
  });
});
