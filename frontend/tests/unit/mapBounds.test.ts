import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { searchBox, wrapLongitude } from "@/lib/mapBounds";

// Leaflet's bounds: [[south, west], [north, east]].
const view = (south: number, west: number, north: number, east: number) => [
  [south, west],
  [north, east],
] as [number, number][];

describe("the map's bounds are wrapped before they become the search box", () => {
  it("leaves an ordinary view as it is", () => {
    expect(searchBox(view(50.6, 7.0, 50.8, 7.2))).toEqual([7.0, 50.6, 7.2, 50.8]);
  });

  it("wraps a view panned east past the date line", () => {
    expect(searchBox(view(-20, 170, -10, 190))).toEqual([170, -20, -170, -10]);
    expect(searchBox(view(-20, 190, -10, 200))).toEqual([-170, -20, -160, -10]);
  });

  it("wraps a view panned west past the date line", () => {
    expect(searchBox(view(60, -190, 70, -170))).toEqual([170, 60, -170, 70]);
    expect(searchBox(view(60, -560, 70, -550))).toEqual([160, 60, 170, 70]);
  });

  it("a view 360 degrees wide or more is the whole width", () => {
    expect(searchBox(view(-80, -300, 80, 400))).toEqual([-180, -80, 180, 80]);
  });

  it("keeps the edges of the world on their own side", () => {
    expect(searchBox(view(0, 180, 10, 200))).toEqual([-180, 0, -160, 10]);
    expect(searchBox(view(0, 160, 10, 180))).toEqual([160, 0, 180, 10]);
    expect(searchBox(view(0, -200, 10, -180))).toEqual([160, 0, 180, 10]);
  });

  it("clamps latitudes beyond the poles", () => {
    expect(searchBox(view(-95, 0, 91, 10))).toEqual([0, -90, 10, 90]);
  });

  it("wraps longitudes as the query API does", () => {
    expect([190, -185, 180, -180, 540, -540].map(wrapLongitude)).toEqual([
      -170, 175, 180, -180, -180, -180,
    ]);
  });

  it("no component builds a search box from the bounds by hand", () => {
    const files = (dir: string): string[] =>
      readdirSync(dir).flatMap((name) => {
        const path = join(dir, name);
        return statSync(path).isDirectory()
          ? files(path)
          : /\.tsx?$/.test(name)
            ? [path]
            : [];
      });
    const byHand = files("src").filter((file) =>
      /bounds\[0\]\[1\],\s*bounds\[0\]\[0\]/.test(readFileSync(file, "utf8"))
    );
    expect(byHand).toEqual([]);
  });
});
