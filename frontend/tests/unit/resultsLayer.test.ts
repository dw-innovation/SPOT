import type { FeatureCollection } from "geojson";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/map/Popup", () => ({ default: () => null }));
vi.mock("@/lib/utils", () => ({ trackAction: vi.fn() }));
// Leaflet needs a browser at import; these tests use none of it.
vi.mock("leaflet", () => ({ default: {}, LatLng: class {} }));

import { minAreaForZoom, visibleResults } from "@/lib/geoSpatialHelpers";
import { bindPopupToLayer } from "@/lib/mapStyleUtils";

// A layer with Leaflet's event methods, enough for bindPopupToLayer.
const fakeLayer = () => {
  const handlers: Record<string, (() => void)[]> = {};
  return {
    bindPopup: vi.fn(),
    on: (event: string, handler: () => void) => {
      (handlers[event] ??= []).push(handler);
    },
    fire: (event: string) => handlers[event]?.forEach((h) => h()),
  };
};

const fakeDeps = () => {
  const roots: { render: ReturnType<typeof vi.fn>; unmount: ReturnType<typeof vi.fn> }[] = [];
  return {
    roots,
    deps: {
      createContainer: () => ({}) as HTMLElement,
      createRoot: () => {
        const root = { render: vi.fn(), unmount: vi.fn() };
        roots.push(root);
        return root;
      },
    },
  };
};

const FEATURE = { type: "Feature", geometry: { type: "Point", coordinates: [7, 50] }, properties: {} } as GeoJSON.Feature;

describe("the results layer", () => {
  it("makes no React root for a popup that is never opened", () => {
    const { roots, deps } = fakeDeps();
    for (let i = 0; i < 500; i++) bindPopupToLayer(FEATURE, fakeLayer() as never, deps);
    expect(roots).toHaveLength(0);
  });

  it("unmounts a popup's root when it closes and makes a new one when it opens again", async () => {
    const { roots, deps } = fakeDeps();
    const layer = fakeLayer();
    bindPopupToLayer(FEATURE, layer as never, deps);
    layer.fire("popupopen");
    expect(roots).toHaveLength(1);
    expect(roots[0].render).toHaveBeenCalledTimes(1);
    layer.fire("popupclose");
    await Promise.resolve();
    expect(roots[0].unmount).toHaveBeenCalledTimes(1);
    layer.fire("popupopen");
    expect(roots).toHaveLength(2);
  });

  it("keeps the same data within a zoom step, so the layer is not rebuilt at every zoom", () => {
    expect(minAreaForZoom(13)).toBe(minAreaForZoom(14));
    expect(minAreaForZoom(14)).toBe(minAreaForZoom(15));
    expect(minAreaForZoom(16)).not.toBe(minAreaForZoom(15));
    const steps = new Set(Array.from({ length: 19 }, (_, zoom) => minAreaForZoom(zoom)));
    expect(steps.size).toBe(7); // 7 rebuilds from zoom 0 to 18, not 19
  });

  it("draws small polygons as dots and leaves out hidden sets", () => {
    const square = (size: number) => ({
      type: "Polygon" as const,
      coordinates: [[[7, 50], [7 + size, 50], [7 + size, 50 + size], [7, 50 + size], [7, 50]]],
    });
    const data: FeatureCollection = {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: square(0.0001), properties: { set_name: "park", center: { type: "Point", coordinates: [7.00005, 50.00005] } } },
        { type: "Feature", geometry: square(0.01), properties: { set_name: "park", center: { type: "Point", coordinates: [7.005, 50.005] } } },
        { type: "Feature", geometry: { type: "Point", coordinates: [7, 50] }, properties: { set_name: "cafe" } },
      ],
    };
    const shown = visibleResults(data, minAreaForZoom(12), ["park"]);
    expect(shown.features.map((f) => f.geometry.type)).toEqual(["Point", "Polygon"]);
  });
});
