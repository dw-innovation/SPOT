import { describe, expect, it } from "vitest";

import { bindMapListeners } from "@/lib/mapListeners";

// A stand-in for a Leaflet map: on/off as Leaflet does them, by reference.
const fakeMap = () => {
  const listeners = new Map<string, Set<() => void>>();
  return {
    on(event: string, fn: () => void) {
      if (!listeners.has(event)) listeners.set(event, new Set());
      listeners.get(event)!.add(fn);
      return this;
    },
    off(event: string, fn: () => void) {
      listeners.get(event)?.delete(fn);
      return this;
    },
    fire(event: string) {
      listeners.get(event)?.forEach((fn) => fn());
    },
    count: () => [...listeners.values()].reduce((n, set) => n + set.size, 0),
  };
};

describe("map listeners are removed again", () => {
  it("leaves no listener behind after cleanup", () => {
    const map = fakeMap();
    let moves = 0;
    const unbind = bindMapListeners(map, { moveend: () => moves++, zoomend: () => {} });
    expect(map.count()).toBe(2);
    map.fire("moveend");
    expect(moves).toBe(1);
    unbind();
    expect(map.count()).toBe(0);
    map.fire("moveend");
    expect(moves).toBe(1);
  });

  it("does not pile up when the effect runs again", () => {
    const map = fakeMap();
    for (let i = 0; i < 5; i++) {
      const unbind = bindMapListeners(map, { moveend: () => {}, zoomend: () => {} });
      if (i < 4) unbind();
    }
    expect(map.count()).toBe(2);
  });
});
