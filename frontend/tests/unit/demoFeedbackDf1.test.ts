import { readFileSync } from "node:fs";
import path from "node:path";

import { beforeEach, describe, expect, it, vi } from "vitest";

import { firstAnswerStep } from "@/lib/chat";
import { boundsAroundPoint, coordinatesOf, panToPlace } from "@/lib/focus";
import useChatStore from "@/stores/useChatStore";
import useMapStore from "@/stores/useMapStore";
import useResultsStore from "@/stores/useResultsStore";

// The user's test of the demo, 30 Nov 2026: a message that is only a location shows it on the map.

const source = (file: string) => readFileSync(path.join(__dirname, "..", "..", "src", file), "utf8");

beforeEach(() => {
  useChatStore.getState().reset();
  useMapStore.getState().setFocusPoint(null);
  useResultsStore.getState().clearGeoJSON();
});

describe("a message that is only a location shows it on the map", () => {
  it("reads the coordinates the chat names and centres a small box on them", () => {
    expect(coordinatesOf("50.935173, 6.953101")).toEqual([50.935173, 6.953101]);
    expect(coordinatesOf("-33.86; 151.21")).toEqual([-33.86, 151.21]);
    expect(coordinatesOf("Paris")).toBeNull();
    expect(coordinatesOf("95.1, 6.9")).toBeNull();
    const [[s, w], [n, e]] = boundsAroundPoint([50.935173, 6.953101]);
    expect((s + n) / 2).toBeCloseTo(50.935173, 6);
    expect((w + e) / 2).toBeCloseTo(6.953101, 6);
    expect(n - s).toBeLessThan(0.01);
  });

  it("moves the map and drops a marker without asking the geocoder", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    expect(await panToPlace("50.935173, 6.953101")).toBe(true);
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(useMapStore.getState().focusPoint).toEqual({ point: [50.935173, 6.953101], label: "50.935173, 6.953101" });
    vi.unstubAllGlobals();
  });

  it("a named place gets the geocoder's box and a marker at its centre", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ features: [{ bbox: [6.9, 50.9, 7.0, 51.0], center: [6.95, 50.94] }] })))
    );
    expect(await panToPlace("Kölner Dom")).toBe(true);
    expect(useMapStore.getState().focusPoint?.point).toEqual([50.94, 6.95]);
    vi.unstubAllGlobals();
  });

  it("an answer without a search is no search: the chat goes on and nothing is queried", () => {
    const empty = { area: { type: "bbox" }, nodes: [], edges: [] };
    expect(firstAnswerStep({ imr: empty, history: [{ role: "assistant", content: "The map shows it." }] })).toBe(
      "chatOnly"
    );
    const step = source("components/InputStepper/NaturalLanguageTransformationStep/NaturalLanguageTransformationStep.tsx");
    expect(step).toMatch(/step === "chatOnly"\) \{\s*\/\/[^\n]*\n\s*clearLastSearch\(\);/);
  });

  it("the marker is drawn on the map", () => {
    expect(source("components/map/MapContainer.tsx")).toMatch(/<FocusMarker \/>/);
  });
});
