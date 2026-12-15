import type { Feature, FeatureCollection, GeoJsonProperties, Geometry } from "geojson";

// The rest of the interface: pure helpers for "near me", a place the chat
// was asked to show, raw OSM tags in the GeoJSON export, the density view of
// the results, option buttons for tag candidates, the reasons of a thumbs-down
// and the signals of an undo and a hand edit.

export type Bounds = [[number, number], [number, number]];

/** A box of about 2 x 2 radii around a point, as the map's bounds ([south, west], [north, east]). */
export const nearMeBounds = (lat: number, lng: number, radiusM = 1000): Bounds => {
  // 111,320 m is one degree of latitude; a degree of longitude is that times cos(lat),
  // kept above 0.01 so the box stays finite near the poles.
  const dLat = radiusM / 111_320;
  const dLng = radiusM / (111_320 * Math.max(Math.cos((lat * Math.PI) / 180), 0.01));
  return [
    [lat - dLat, lng - dLng],
    [lat + dLat, lng + dLng],
  ];
};

/** The map's bounds of a geocoder's box [west, south, east, north], or null for anything else. */
export const boundsOfBbox = (bbox: unknown): Bounds | null => {
  if (!Array.isArray(bbox) || bbox.length !== 4 || !bbox.every((n) => typeof n === "number" && Number.isFinite(n))) {
    return null;
  }
  const [west, south, east, north] = bbox as number[];
  if (south >= north || west >= east || Math.abs(south) > 90 || Math.abs(north) > 90) return null;
  return [
    [south, west],
    [north, east],
  ];
};

/** One point for each result, [lat, lng]: its centre, else the point itself. */
export const heatPoints = (geoJSON: FeatureCollection | null): [number, number][] => {
  const points: [number, number][] = [];
  for (const feature of geoJSON?.features ?? []) {
    const centre = (feature.properties as { center?: { coordinates?: unknown } } | null)?.center?.coordinates;
    const coords =
      Array.isArray(centre) && centre.length >= 2
        ? centre
        : feature.geometry?.type === "Point"
          ? feature.geometry.coordinates
          : null;
    if (coords && typeof coords[0] === "number" && typeof coords[1] === "number") {
      // GeoJSON positions are [lng, lat]; the heat layer takes [lat, lng].
      points.push([coords[1], coords[0]]);
    }
  }
  return points;
};

export const tagsOf = (properties: GeoJsonProperties): Record<string, unknown> => {
  const raw = properties?.tags;
  if (typeof raw === "string") {
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
    } catch {
      return {};
    }
  }
  return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
};

const osmRef = (id: unknown): string | undefined => {
  const first = Array.isArray(id) ? id[0] : id;
  // The id may be a list or a comma-joined string; only the first object is used.
  const text = typeof first === "string" ? first.split(",")[0].trim() : "";
  // the query API writes "node/42" (the path of openstreetmap.org); the short form "n42" is read too
  const long = /^(node|way|relation)\/(\d+)$/.exec(text);
  if (long) return `${long[1]}/${long[2]}`;
  const short = /^([nwr])(\d+)$/.exec(text);
  return short ? `${{ n: "node", w: "way", r: "relation" }[short[1] as "n" | "w" | "r"]}/${short[2]}` : undefined;
};

/**
 * A copy of the results for GIS tools: the raw OSM tags are properties of their own
 * (`amenity`, `name`, ... as OpenStreetMap has them), next to `@id` ("node/1"). The live results
 * and the plain export stay as they are.
 */
export const rawTagsGeoJSON = (geoJSON: FeatureCollection): FeatureCollection => ({
  ...geoJSON,
  features: geoJSON.features.map((feature): Feature<Geometry, GeoJsonProperties> => {
    const ref = osmRef(feature.properties?.osm_ids ?? feature.properties?.primary_osm_ids);
    return {
      type: "Feature",
      geometry: feature.geometry,
      properties: {
        ...(ref ? { "@id": ref } : {}),
        ...(feature.properties?.set_name ? { "@set": feature.properties.set_name } : {}),
        ...tagsOf(feature.properties),
      },
    };
  }),
});

export type TagCandidates = {
  entity: number;
  name: string;
  close: number;
  candidates: { name: string; score: number; descriptors?: string[] }[];
};

export type CandidateOptions = { entity: number; name: string; options: string[] };

/** What the user may pick when the chat's tag candidates are close: the first `close` ones, at most four. */
export const candidateOptions = (found: unknown): CandidateOptions[] => {
  if (!Array.isArray(found)) return [];
  return found.flatMap((item: TagCandidates) => {
    if (!item || typeof item.name !== "string" || !Array.isArray(item.candidates) || !(item.close > 1)) return [];
    const options = item.candidates
      .slice(0, Math.min(item.close, 4))
      .map((c) => c?.name)
      .filter((n): n is string => typeof n === "string" && n.trim().length > 0 && n.length <= 80);
    return options.length > 1 ? [{ entity: item.entity, name: item.name.slice(0, 80), options }] : [];
  });
};

/** What the button sends: the user's own pick, in words the chat reads as a rename. */
export const pickMessage = (entityName: string, option: string) => `By ${entityName} I mean ${option}`;

export const FEEDBACK_REASONS = [
  { id: "place", label: "Wrong place" },
  { id: "object", label: "Wrong objects" },
  { id: "distance", label: "Wrong distance" },
  { id: "other", label: "Something else" },
] as const;

export type FeedbackReason = (typeof FEEDBACK_REASONS)[number]["id"];

export const cleanReasons = (value: unknown): FeedbackReason[] =>
  Array.isArray(value)
    ? FEEDBACK_REASONS.map((r) => r.id).filter((id) => value.includes(id))
    : [];

/** The two signals: counts only, never text. */
export const SIGNALS = ["undo", "handEdit"] as const;
export type Signal = (typeof SIGNALS)[number];
export const isSignal = (value: unknown): value is Signal => SIGNALS.includes(value as Signal);

/** One line before the first message: what SPOT cannot do. */
export const CANT_DO_LINE =
  "SPOT searches the map as it is now, not photos, other data (weather, traffic, prices), the past or live events.";
