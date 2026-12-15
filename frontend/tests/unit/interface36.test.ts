import { readFileSync } from "node:fs";
import path from "node:path";

import type { FeatureCollection } from "geojson";
import { NextRequest } from "next/server";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeMongo } from "./helpers/fakeMongo";

// The rest of the interface: "near me", "show me X", raw tags in the
// GeoJSON export, the density view, option buttons, the line before the
// first message, reasons of a thumbs-down, undo and hand edits as signals.

const mongo = vi.hoisted(() => ({ current: undefined as unknown as ReturnType<typeof fakeMongo> }));
vi.mock("@/lib/mongoClient", () => ({ default: async () => mongo.current.client }));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
const user = vi.hoisted(() => ({ session: { user: { name: "Ann", email: "ann@example.org" } } as unknown }));
vi.mock("next-auth", () => ({ getServerSession: vi.fn(async () => user.session) }));

import { STORES } from "@/lib/diskLimit";
import { panToPlace } from "@/lib/focus";
import {
  boundsOfBbox,
  candidateOptions,
  CANT_DO_LINE,
  cleanReasons,
  heatPoints,
  nearMeBounds,
  pickMessage,
  rawTagsGeoJSON,
} from "@/lib/interface36";
import { resetSignalsForTests, sendSignal } from "@/lib/signals";
import useChatStore from "@/stores/useChatStore";
import useMapStore from "@/stores/useMapStore";
import useResultsStore from "@/stores/useResultsStore";

import { GET as chatModel, modelFromHealth } from "../../src/app/api/chatModel/route";
import { feedbackRecord } from "../../src/app/api/saveFeedback/route";
import { POST as signal } from "../../src/app/api/signal/route";

const source = (file: string) => readFileSync(path.join(__dirname, "..", "..", "src", file), "utf8");
const post = (url: string, body: unknown) =>
  new NextRequest(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Request-ID": "req-12345678" },
    body: JSON.stringify(body),
  });

const results = (): FeatureCollection => ({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      geometry: { type: "Point", coordinates: [7.1, 50.7] },
      properties: {
        set_name: "cafe",
        osm_ids: ["n42"],
        center: { type: "Point", coordinates: [7.1, 50.7] },
        tags: JSON.stringify({ amenity: "cafe", name: "Cafe Rheinblick" }),
      },
    },
    {
      type: "Feature",
      geometry: { type: "Polygon", coordinates: [[[7, 50], [7.1, 50], [7.1, 50.1], [7, 50]]] },
      properties: { set_name: "park", osm_ids: ["w7"], center: { type: "Point", coordinates: [7.05, 50.03] }, tags: { leisure: "park" } },
    },
  ],
});

afterEach(() => vi.unstubAllGlobals());

describe("near me", () => {
  it("is a box of about two radii around the position, wider in longitude away from the equator", () => {
    const [[s, w], [n, e]] = nearMeBounds(50, 7, 1000);
    expect(n - s).toBeCloseTo(0.018, 2);
    expect(e - w).toBeGreaterThan(n - s);
    expect((n + s) / 2).toBeCloseTo(50, 6);
  });

  it("moves the map only after a click, and sends the position nowhere", () => {
    const button = source("components/map/MapControls/NearMeButton.tsx");
    expect(button.match(/getCurrentPosition\(/g)).toHaveLength(1);
    expect(button).toMatch(/const locate = \(\) => \{[\s\S]*getCurrentPosition/);
    expect(button).not.toMatch(/fetch\(|sendBeacon|XMLHttpRequest/);
    expect(source("components/map/MapControls/MapControls.tsx")).toMatch(/<NearMeButton \/>/);
  });
});

describe("show me a place", () => {
  it("reads the geocoder's box and refuses anything else", () => {
    expect(boundsOfBbox([2.2, 48.8, 2.5, 48.9])).toEqual([[48.8, 2.2], [48.9, 2.5]]);
    for (const bad of [undefined, [1, 2, 3], [2.5, 48.8, 2.2, 48.9], [0, 95, 1, 99], ["a", 1, 2, 3]]) {
      expect(boundsOfBbox(bad)).toBeNull();
    }
  });

  it("pans the map to the first hit", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ features: [{ bbox: [2.2, 48.8, 2.5, 48.9], place_name_en: "Paris" }] }))
    );
    expect(await panToPlace("Paris")).toBe(true);
    expect(useMapStore.getState().bounds).toEqual([[48.8, 2.2], [48.9, 2.5]]);
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ features: [] })));
    expect(await panToPlace("Nowhereville")).toBe(false);
  });

  it("is read from both answers of the chat: the first message and a later turn", () => {
    expect(source("components/QueryPanel/ChatPanel.tsx")).toMatch(/data\.focus && !data\.refusal\) void panToPlace\(data\.focus\)/);
    expect(source("components/InputStepper/NaturalLanguageTransformationStep/NaturalLanguageTransformationStep.tsx")).toMatch(
      /data\.focus && !data\.refusal\) void panToPlace\(data\.focus\)/
    );
  });
});

describe("raw tags in the GeoJSON export", () => {
  it("makes the OSM tags properties of their own, with the object's id, and leaves the live results alone", () => {
    const live = results();
    const raw = rawTagsGeoJSON(live);
    expect(raw.features[0].properties).toEqual({ "@id": "node/42", "@set": "cafe", amenity: "cafe", name: "Cafe Rheinblick" });
    expect(raw.features[1].properties).toEqual({ "@id": "way/7", "@set": "park", leisure: "park" });
    expect(live).toEqual(results());
  });

  it("is an extra button of the download dialog; the old two stay", () => {
    const dialog = source("components/dialogs/DownloadResultsDialog/DownloadResultsDialog.tsx");
    expect(dialog).toContain('handleSaveClick("geojson-tags")');
    expect(dialog).toContain('handleSaveClick("geojson")');
    expect(dialog).toContain('handleSaveClick("kml")');
  });

  it("reads the id as the query API writes it (node/42) and as a list", () => {
    const longForm = results();
    longForm.features[0].properties!.osm_ids = "node/42";
    longForm.features[1].properties!.osm_ids = ["relation/9", "way/1"];
    expect(rawTagsGeoJSON(longForm).features.map((f) => f.properties!["@id"])).toEqual(["node/42", "relation/9"]);
  });

  it("copes with tags that are not JSON", () => {
    const odd = results();
    odd.features[0].properties!.tags = "not json";
    expect(rawTagsGeoJSON(odd).features[0].properties).toEqual({ "@id": "node/42", "@set": "cafe" });
  });
});

describe("the density of the results", () => {
  it("is one point per result, by its centre, else the point itself", () => {
    expect(heatPoints(results())).toEqual([[50.7, 7.1], [50.03, 7.05]]);
    expect(heatPoints(null)).toEqual([]);
    const bare = { type: "FeatureCollection", features: [{ type: "Feature", geometry: { type: "Point", coordinates: [1, 2] }, properties: {} }] } as FeatureCollection;
    expect(heatPoints(bare)).toEqual([[2, 1]]);
  });

  it("is off until the legend's checkbox turns it on", () => {
    expect(useResultsStore.getState().showHeatmap).toBe(false);
    useResultsStore.getState().toggleHeatmap();
    expect(useResultsStore.getState().showHeatmap).toBe(true);
    useResultsStore.getState().toggleHeatmap(false);
    expect(useResultsStore.getState().showHeatmap).toBe(false);
    expect(source("components/map/MapContainer.tsx")).toMatch(/<HeatLayer \/>/);
    expect(source("components/map/MapLegend/MapLegend.tsx")).toMatch(/<HeatmapLegend \/>/);
  });
});

describe("option buttons", () => {
  const found = [
    { entity: 0, name: "football field", close: 3, candidates: [{ name: "soccer field", score: 0.9 }, { name: "pitch", score: 0.88 }, { name: "sports ground", score: 0.87 }, { name: "park", score: 0.5 }] },
    { entity: 1, name: "bin", close: 1, candidates: [{ name: "waste basket", score: 0.9 }, { name: "recycling", score: 0.4 }] },
  ];

  it("offers the close candidates only, at most four, and the pick is a plain message", () => {
    expect(candidateOptions(found)).toEqual([{ entity: 0, name: "football field", options: ["soccer field", "pitch", "sports ground"] }]);
    expect(candidateOptions(undefined)).toEqual([]);
    expect(candidateOptions([{ entity: 0, name: "x", close: 9, candidates: Array.from({ length: 9 }, (_, i) => ({ name: `c${i}`, score: 1 })) }])[0].options).toHaveLength(4);
    expect(pickMessage("football field", "pitch")).toBe("By football field I mean pitch");
  });

  it("drops anything that is not a short name", () => {
    expect(candidateOptions([{ entity: 0, name: "x", close: 2, candidates: [{ name: "a".repeat(200), score: 1 }, { name: " ", score: 1 }] }])).toEqual([]);
  });

  it("the store keeps them and a new search forgets them", () => {
    useChatStore.getState().setCandidates(candidateOptions(found));
    expect(useChatStore.getState().candidates).toHaveLength(1);
    useChatStore.getState().reset();
    expect(useChatStore.getState().candidates).toEqual([]);
  });
});

describe("one line before the first message", () => {
  it("says what SPOT cannot do, and is on the start panel", () => {
    expect(CANT_DO_LINE).toMatch(/photos/);
    expect(CANT_DO_LINE.length).toBeLessThan(200);
    expect(source("components/QueryPanel/PromptInput.tsx")).toMatch(/\{CANT_DO_LINE\}/);
  });
});

describe("reasons of a thumbs-down, undo and hand edits", () => {
  beforeEach(() => {
    mongo.current = fakeMongo();
    user.session = { user: { name: "Ann", email: "ann@example.org" } };
    resetSignalsForTests();
  });

  it("keeps the reasons from the fixed list, with or without the agreement, and drops the rest", () => {
    expect(cleanReasons(["place", "x", "distance", 5])).toEqual(["place", "distance"]);
    const payload = { data: { feedback: false, text: "a comment", reasons: ["place", "nonsense"] } };
    expect(feedbackRecord(payload, false)).toEqual({ data: { feedback: false, reasons: ["place"] } });
    expect(feedbackRecord(payload, true)).toEqual({ data: { feedback: false, text: "a comment", reasons: ["place"] } });
  });

  it("shows the reasons after a thumbs-down, and a report link only where one is set", () => {
    const panel = source("components/FeedbackButton/FeedbackButton.tsx");
    expect(panel).toMatch(/thumbsFeedback === false && \(/);
    expect(panel).toMatch(/NEXT_PUBLIC_REPORT_URL/);
    expect(panel).toMatch(/thumbs !== undefined && setThumbsFeedback\(thumbs\)/);
  });

  it("stores the two known signals as a name and a time, nothing else", async () => {
    const stored = await signal(post("http://spot.example/api/signal", { name: "undo", text: "my private words" }));
    expect(stored.status).toBe(200);
    const [doc] = mongo.current.docs("signals");
    expect(Object.keys(doc).sort()).toEqual(["date", "name", "userId"]);
    expect(doc.name).toBe("undo");
    expect((await signal(post("http://spot.example/api/signal", { name: "anything" }))).status).toBe(400);
    expect((await signal(post("http://spot.example/api/signal", {}))).status).toBe(400);
    user.session = null;
    expect((await signal(post("http://spot.example/api/signal", { name: "handEdit" }))).status).toBe(401);
    expect(mongo.current.docs("signals")).toHaveLength(1);
  });

  it("stores at most one signal per user and name in a window, also when the route is called directly", async () => {
    expect((await signal(post("http://spot.example/api/signal", { name: "undo" }))).status).toBe(200);
    expect((await signal(post("http://spot.example/api/signal", { name: "undo" }))).status).toBe(429);
    expect((await signal(post("http://spot.example/api/signal", { name: "handEdit" }))).status).toBe(200);
    expect(mongo.current.docs("signals")).toHaveLength(2);
    mongo.current.docs("signals")[0].date = new Date(Date.now() - 6_000);
    expect((await signal(post("http://spot.example/api/signal", { name: "undo" }))).status).toBe(200);
    expect(mongo.current.docs("signals")).toHaveLength(3);
  });

  it("sends a signal at most once per window and never any text", () => {
    const fetchMock = vi.fn(async () => Response.json({}));
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("window", {});
    expect(sendSignal("handEdit", 1_000)).toBe(true);
    expect(sendSignal("handEdit", 2_000)).toBe(false);
    expect(sendSignal("handEdit", 7_000)).toBe(true);
    expect(sendSignal("undo", 2_000)).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    for (const call of fetchMock.mock.calls as unknown as [string, { body: string }][]) {
      expect(JSON.parse(call[1].body)).toEqual({ name: expect.stringMatching(/^(undo|handEdit)$/) });
    }
  });

  it("is counted where the user edits: the panel's editors and the JSON editor, and by Undo", () => {
    const store = source("stores/useSpotQueryStore.ts");
    expect(store.match(/sendSignal\("handEdit"\)/g)).toHaveLength(7);
    expect(source("components/SpotQueryEditor/SpotQueryEditor.tsx")).toMatch(/sendSignal\("handEdit"\)/);
    expect(source("components/QueryPanel/ChatPanel.tsx")).toMatch(/sendSignal\("undo"\)/);
  });

  it("has a store with the disk limit", () => {
    expect(STORES.map((s) => s.collection)).toContain("signals");
  });
});

describe("the model's name before the first answer", () => {
  it("is read from the chat API's health and passed on as the name only", async () => {
    expect(modelFromHealth({ status: "ok", model: "gpt-oss-120b" })).toBe("gpt-oss-120b");
    expect(modelFromHealth({ model: "<script>alert(1)</script>" })).toBeNull();
    expect(modelFromHealth({ model: 7 })).toBeNull();
    expect(modelFromHealth(null)).toBeNull();

    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    const fetchMock = vi.fn(async () => Response.json({ status: "ok", chat: "on", model: "m-1", secret: "x" }));
    vi.stubGlobal("fetch", fetchMock);
    const body = await (await chatModel()).json();
    expect(body).toEqual({ model: "m-1" });
    expect(fetchMock).toHaveBeenCalledWith("http://chat.example/health", expect.anything());
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("down"); }));
    expect(await (await chatModel()).json()).toEqual({ model: null });
    vi.unstubAllEnvs();
    expect(await (await chatModel()).json()).toEqual({ model: null });
  });

  it("is asked by the note on every screen, so it shows before sign-in", async () => {
    const { AiNoteView } = await import("@/components/AiNote/AiNote");
    expect(renderToStaticMarkup(React.createElement(AiNoteView, { model: "m-1", onOpen: () => undefined }))).toContain("Model: m-1.");
    expect(source("components/AiNote/AiNote.tsx")).toMatch(/fetch\("\/api\/chatModel"\)/);
    useChatStore.getState().setModel("m-1");
    expect(useChatStore.getState().model).toBe("m-1");
  });
});

describe("the map draws the part of the area that was searched", () => {
  const square = { type: "Polygon", coordinates: [[[0, 0], [3, 0], [3, 3], [0, 3], [0, 0]]] };

  it("cuts the outline to the window the query API uses", async () => {
    const { cutAreaPart, searchAreaShape } = await import("@/lib/searchArea");
    const xs = (shape: any) => (shape.geometry.coordinates[0] as number[][]).map((p) => p[0]);
    const ys = (shape: any) => (shape.geometry.coordinates[0] as number[][]).map((p) => p[1]);
    const north = cutAreaPart({ type: "Feature", geometry: square, properties: {} }, "north") as any;
    expect([Math.min(...ys(north)), Math.max(...ys(north)), Math.min(...xs(north)), Math.max(...xs(north))]).toEqual([1.5, 3, 0, 3]);
    const centre = cutAreaPart({ type: "Feature", geometry: square, properties: {} }, "center") as any;
    expect([Math.min(...xs(centre)), Math.max(...xs(centre))]).toEqual([1, 2]);
    const sw = cutAreaPart(square, "southwest") as any;
    expect([Math.max(...xs(sw)), Math.max(...ys(sw))]).toEqual([1.5, 1.5]);
    // no part, an unknown part: the whole outline
    expect(cutAreaPart(square, undefined)).toBe(square);
    expect(cutAreaPart(square, "up")).toBe(square);
    // the search area of a search with a part is the part
    const shape = searchAreaShape({ type: "area", value: "X", geometry: JSON.stringify(square), part: "east" } as never, undefined) as any;
    expect(Math.min(...xs(shape))).toBe(1.5);
  });
});

describe("Undo asks for the search of the restored state again", () => {
  it("drops that state's cached answer first, so the step ends", () => {
    const panel = source("components/QueryPanel/ChatPanel.tsx");
    expect(panel).toMatch(/removeQueries\(\{ queryKey: \["osmData", JSON\.stringify\(previous\.spotQuery\)\] \}\);\s+setSpotQuery\(previous\.spotQuery\)/);
  });
});
