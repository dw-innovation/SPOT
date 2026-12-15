import { bbox as turfBbox, buffer, circle } from "@turf/turf";
import type { Feature, FeatureCollection, Geometry } from "geojson";

import { areaCandidates } from "@/lib/geocoding";
import { parseLength } from "@/lib/units";
import { NominatimPlace } from "@/types/nominatim";
import { Along, Area, Circle, SearchArea } from "@/types/spotQuery";

/**
 * The kinds of area imr.v2 added, looked up the way a named area is
 * (Nominatim through the app's server):
 *
 * - a circle: everything within its radius of a point. The point is the
 *   coordinates in its name ("50.7374, 7.0982", latitude first as people
 *   write them), else Nominatim's first answer for the name (an address, a
 *   town: its point);
 * - a band along a line: Nominatim's first answer for the name whose shape
 *   is a line (a road, a river), else its first answer with any shape;
 * - several areas: each name as a named area (`areaCandidates`), the first
 *   candidate of each.
 *
 * Mirrored in kid2-spot-benchmark's e2e/geocode.py (the recorded answers).
 */

export type Search = (q: string) => Promise<NominatimPlace[]>;

export class AreaNotFoundError extends Error {
  constructor(readonly name: string) {
    super(`noLocations: no place found for '${name}'`);
  }
}

export const isFlexibleArea = (area: SearchArea | undefined): boolean =>
  area?.type === "circle" || area?.type === "along" || area?.type === "areas";

const DEGREES = String.raw`([-+]?\d{1,3}(?:[.,]\d+)?)\s*°?\s*`;
// Latitude first, then longitude, each with an optional N/S or E/W letter,
// separated by a comma, semicolon or space.
const COORDINATES = new RegExp(
  String.raw`^\s*${DEGREES}([NS])?\s*[,;\s]\s*${DEGREES}([EW])?\s*$`,
  "i"
);

/**
 * [lon, lat] of coordinates as people write them: latitude first
 * ("50.7374, 7.0982", "50.7374° N 7.0982° E", "-33.86, 151.2"); null for
 * anything else.
 */
export const parseCoordinates = (text: string): number[] | null => {
  const match = COORDINATES.exec(text ?? "");
  if (!match) return null;
  const read = (value: string) => parseFloat(value.replace(",", "."));
  let lat = read(match[1]);
  let lon = read(match[3]);
  if (match[2]?.toUpperCase() === "S") lat = -Math.abs(lat);
  if (match[4]?.toUpperCase() === "W") lon = -Math.abs(lon);
  if (!(Math.abs(lat) <= 90 && Math.abs(lon) <= 180)) return null;
  return [lon, lat];
};

const LINES = new Set(["LineString", "MultiLineString"]);

/** The point of the first answer, as [lon, lat]. */
export const firstPoint = (results: NominatimPlace[]): number[] | null => {
  for (const place of results) {
    const lon = Number(place.lon);
    const lat = Number(place.lat);
    if (Number.isFinite(lon) && Number.isFinite(lat)) return [lon, lat];
  }
  return null;
};

/** The shape of the first answer that is a line, else of the first answer with a shape. */
export const firstLine = (results: NominatimPlace[]): Geometry | null =>
  results.find((place) => LINES.has(place.geojson?.type ?? ""))?.geojson ??
  results.find((place) => place.geojson?.type)?.geojson ??
  null;

const resolveCircle = async (area: Circle, search: Search): Promise<Circle> => {
  const center =
    parseCoordinates(area.value) ?? firstPoint(await search(area.value));
  if (!center) throw new AreaNotFoundError(area.value);
  return { ...area, center };
};

const resolveAlong = async (area: Along, search: Search): Promise<Along> => {
  const geometry = firstLine(await search(area.value));
  if (!geometry) throw new AreaNotFoundError(area.value);
  return { ...area, geometry };
};

const resolveNamed = async (area: Area, search: Search): Promise<Area> => {
  if (area.geometry) return area;
  const [first] = await areaCandidates(area.value, await search(area.value), search);
  if (!first) throw new AreaNotFoundError(area.value);
  return { ...area, value: first.display_name || area.value, geometry: first.geojson };
};

/** The area with every centre, line and outline looked up (a named area: its first candidate). */
export const resolveFlexibleArea = async (
  area: SearchArea,
  search: Search
): Promise<SearchArea> => {
  if (area.type === "circle") return area.center ? area : resolveCircle(area, search);
  if (area.type === "along") return area.geometry ? area : resolveAlong(area, search);
  if (area.type === "areas") {
    const parts: (Area | Circle | Along)[] = [];
    // one after the other: Nominatim takes one request per second
    for (const part of area.areas) {
      parts.push(
        (await resolveFlexibleArea(part, search)) as Area | Circle | Along
      );
    }
    return { ...area, areas: parts };
  }
  if (area.type === "area") return resolveNamed(area, search);
  return area;
};

const kilometres = (radius: string): number | null => {
  const metres = parseLength(radius);
  return metres && metres > 0 ? metres / 1000 : null;
};

const shapesOf = (area: SearchArea): Feature[] => {
  if (area.type === "circle" && area.center) {
    const km = kilometres(area.radius);
    return km ? [circle(area.center, km, { steps: 64, units: "kilometers" })] : [];
  }
  if (area.type === "along" && area.geometry) {
    const km = kilometres(area.radius);
    const band = km ? buffer(area.geometry, km, { units: "kilometers" }) : undefined;
    if (!band) return [];
    return band.type === "FeatureCollection" ? band.features : [band];
  }
  if (area.type === "area" && area.geometry) {
    return [{ type: "Feature", geometry: area.geometry, properties: {} }];
  }
  if (area.type === "areas") return area.areas.flatMap(shapesOf);
  return [];
};

/** What to draw for a circle, a band or several areas; null before they are looked up. */
export const flexibleAreaShape = (area: SearchArea): FeatureCollection | null => {
  const features = shapesOf(area);
  return features.length ? { type: "FeatureCollection", features } : null;
};

/** [[south, west], [north, east]] of what is drawn, for the map's bounds. */
export const shapeBounds = (shape: FeatureCollection): [[number, number], [number, number]] => {
  const [west, south, east, north] = turfBbox(shape);
  return [
    [south, west],
    [north, east],
  ];
};

const shortName = (name: string) => name.split(",")[0];

/** The area in a few words: "Bonn and Siegburg", "within 2 km of Hauptstraße 5". */
export const areaPhrase = (area: SearchArea): string => {
  if (area.type === "circle" || area.type === "along") {
    return `within ${area.radius} of ${shortName(area.value)}`;
  }
  if (area.type === "areas") {
    const names = area.areas.map((part) =>
      part.type === "area" ? shortName(part.value) : areaPhrase(part)
    );
    return `in ${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  }
  if (area.type === "area") return `in ${shortName(area.value)}`;
  return "in the current map view";
};
