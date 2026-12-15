import { readFileSync } from "node:fs";

import { describe, expect, it, vi } from "vitest";

import { apiErrorFrom, describeError } from "@/lib/apiErrors";
import {
  AreaNotFoundError,
  areaPhrase,
  firstLine,
  firstPoint,
  flexibleAreaShape,
  parseCoordinates,
  resolveFlexibleArea,
} from "@/lib/areaResolve";
import { hasSearchArea, needsAreaLookup, syncChatQuery } from "@/lib/chat";
import { chatAreaToSpotArea } from "@/lib/chatQuery.server";
import { searchAreaShape } from "@/lib/searchArea";
import { NominatimPlace } from "@/types/nominatim";
import { SpotQuery } from "@/types/spotQuery";

// A circle around a point, a band along a line and
// several places at once, from the chat's query to the looked-up imr.v2 area.

const ANSWERS: Record<string, NominatimPlace[]> = JSON.parse(
  readFileSync(new URL("./fixtures/nominatim.json", import.meta.url), "utf8")
).answers;

// Invented answers in Nominatim's shape: an address (a point) and a river (a line).
const place = (over: Partial<NominatimPlace>): NominatimPlace =>
  ({
    place_id: 1,
    licence: "",
    osm_type: "node",
    osm_id: 1,
    lat: "0",
    lon: "0",
    class: "place",
    type: "house",
    place_rank: 30,
    importance: 0.1,
    addresstype: "building",
    name: "",
    display_name: "",
    boundingbox: ["0", "0", "0", "0"],
    geojson: { type: "Point", coordinates: [0, 0] },
    ...over,
  }) as NominatimPlace;

const ADDRESS = place({ lat: "50.7310", lon: "7.0960", geojson: { type: "Point", coordinates: [7.096, 50.731] } });
const RIVER_LINE = { type: "LineString" as const, coordinates: [[7.0, 50.5], [7.2, 50.55]] };
const RIVER = [
  place({ lat: "50.52", lon: "7.1", geojson: { type: "Point", coordinates: [7.1, 50.52] } }),
  place({ osm_type: "relation", osm_id: 2, class: "waterway", type: "river", geojson: RIVER_LINE }),
];

const search = (answers: Record<string, NominatimPlace[]>) =>
  vi.fn(async (q: string) => answers[q] ?? []);

describe("the chat's area becomes an imr.v2 area by name", () => {
  it("converts each kind", () => {
    expect(chatAreaToSpotArea({ type: "circle", value: "Hauptstraße 5, Bonn", radius: "2 km" })).toEqual({
      type: "circle",
      value: "Hauptstraße 5, Bonn",
      radius: "2 km",
    });
    expect(chatAreaToSpotArea({ type: "along", value: "Ahr", radius: "300 m" })).toEqual({
      type: "along",
      value: "Ahr",
      radius: "300 m",
    });
    expect(chatAreaToSpotArea({ type: "areas", values: ["Bonn", "Siegburg"] })).toEqual({
      type: "areas",
      areas: [
        { type: "area", value: "Bonn" },
        { type: "area", value: "Siegburg" },
      ],
    });
    expect(chatAreaToSpotArea({ type: "bbox" })).toEqual({ type: "bbox", bbox: [] });
  });

  it("keeps the chat's kind of area when the next message is sent", () => {
    const spotQuery = {
      area: { type: "areas", areas: [{ type: "area", value: "Bonn, NRW, Germany" }, { type: "area", value: "Siegburg" }] },
      nodes: [],
      edges: [],
    } as unknown as SpotQuery;
    const chat = { area: { type: "areas" as const, values: ["Bonn", "Siegburg"] }, entities: [] };
    expect(syncChatQuery(chat, spotQuery).area).toEqual(chat.area);
  });
});

describe("looking the areas up", () => {
  it("reads coordinates, latitude first", () => {
    expect(parseCoordinates("50.7374, 7.0982")).toEqual([7.0982, 50.7374]);
    expect(parseCoordinates("50.7374° N 7.0982° E")).toEqual([7.0982, 50.7374]);
    expect(parseCoordinates("33.86 S, 151.2 E")).toEqual([151.2, -33.86]);
    expect(parseCoordinates("Hauptstraße 5, Bonn")).toBeNull();
    expect(parseCoordinates("95, 10")).toBeNull();
  });

  it("finds a circle's centre in its coordinates without asking Nominatim", async () => {
    const lookup = search({});
    const area = await resolveFlexibleArea({ type: "circle", value: "50.7374, 7.0982", radius: "500 m" }, lookup);
    expect(area).toMatchObject({ center: [7.0982, 50.7374] });
    expect(lookup).not.toHaveBeenCalled();
  });

  it("finds a circle's centre and a band's line in Nominatim's answers", async () => {
    const lookup = search({ "Hauptstraße 5, Bonn": [ADDRESS], Ahr: RIVER });
    expect(await resolveFlexibleArea({ type: "circle", value: "Hauptstraße 5, Bonn", radius: "1 km" }, lookup)).toMatchObject({
      center: [7.096, 50.731],
    });
    // the river's line, not the point Nominatim ranks first
    expect(await resolveFlexibleArea({ type: "along", value: "Ahr", radius: "300 m" }, lookup)).toMatchObject({
      geometry: RIVER_LINE,
    });
    expect(firstPoint([ADDRESS])).toEqual([7.096, 50.731]);
    expect(firstLine([RIVER[0]])).toEqual(RIVER[0].geojson);
  });

  it("looks several places up one by one, each as a named area", async () => {
    const lookup = search(ANSWERS);
    const area = await resolveFlexibleArea(
      { type: "areas", areas: [{ type: "area", value: "Bonn" }, { type: "area", value: "Athens, Greece" }] },
      lookup
    );
    expect(hasSearchArea(area)).toBe(true);
    expect(area.type === "areas" && area.areas.map((part) => part.value)).toEqual([
      expect.stringMatching(/^Bonn/),
      expect.stringMatching(/^Municipality of Athens/),
    ]);
  });

  it("says which name was not found", async () => {
    await expect(
      resolveFlexibleArea({ type: "along", value: "Invented River", radius: "1 km" }, search({}))
    ).rejects.toBeInstanceOf(AreaNotFoundError);
  });

  it("knows when an area still has to be looked up", () => {
    expect(hasSearchArea({ type: "circle", value: "x", radius: "1 km" })).toBe(false);
    expect(hasSearchArea({ type: "circle", value: "x", radius: "1 km", center: [7, 50] })).toBe(true);
    expect(needsAreaLookup({ type: "along", value: "Ahr", radius: "1 km" })).toBe(true);
    expect(needsAreaLookup({ type: "bbox", bbox: [] })).toBe(false);
  });
});

describe("what the map and the summary show", () => {
  it("draws a circle and a band", () => {
    const circle = flexibleAreaShape({ type: "circle", value: "x", radius: "2 km", center: [7, 50] });
    expect(circle?.features).toHaveLength(1);
    expect(circle?.features[0].geometry.type).toBe("Polygon");
    const band = flexibleAreaShape({ type: "along", value: "Ahr", radius: "300 m", geometry: RIVER_LINE });
    expect(band?.features[0].geometry.type).toBe("Polygon");
    expect(flexibleAreaShape({ type: "circle", value: "x", radius: "2 km" })).toBeNull();
  });

  it("draws the outline the query API searched when it sends one", () => {
    const outline = { type: "Polygon", coordinates: [[[7, 50], [7.1, 50], [7.1, 50.1], [7, 50]]] };
    const sent = { type: "circle" as const, value: "x", radius: "2 km", center: [7, 50] };
    expect(searchAreaShape(sent, { type: "circle", outline: JSON.stringify(outline) })).toEqual(outline);
    expect((searchAreaShape(sent, { type: "circle" }) as { type: string }).type).toBe("FeatureCollection");
  });

  it("says the area in a few words", () => {
    expect(areaPhrase({ type: "circle", value: "Hauptstraße 5, Bonn", radius: "2 km" })).toBe(
      "within 2 km of Hauptstraße 5"
    );
    expect(
      areaPhrase({ type: "areas", areas: [{ type: "area", value: "Bonn, NRW" }, { type: "area", value: "Siegburg" }] })
    ).toBe("in Bonn and Siegburg");
  });

  it("shows how many objects made a large area too large", () => {
    const error = apiErrorFrom(
      422,
      {
        status: "error",
        errorType: "areaInvalid",
        message: "areaExceedsLimit",
        detail: "the area is 41,587 km², larger than 5,000 km², and holds more than 10,000 bench",
        counts: { bench: 10001 },
      },
      "UnknownError"
    );
    expect(error.errorType).toBe("areaExceedsLimit");
    expect(describeError(error.errorType, error.detail).description).toContain("more than 10,000 bench");
  });
});
