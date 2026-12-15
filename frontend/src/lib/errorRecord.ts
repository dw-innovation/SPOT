// What an error record keeps of a search.
//
// The area outline of a named area can hold hundreds of thousands of
// coordinates. Stored whole in one field it made client error reports larger
// than /api/trackError takes (they were lost), and the analytics dashboard's
// XLSX export throws on any cell over 32,767 characters, so every export from
// 16 September 2026 on failed. A record keeps the outline's type, bounding
// box, number of points and a hash instead: enough to tell two areas apart and
// to find the place again, small enough for any sheet.

/** Characters of a search's JSON an error record keeps at most. */
export const MAX_QUERY_CHARS = 8_000;

export type OutlineSummary = {
  summarised: true;
  type: string | null;
  /** [west, south, east, north], or null when no coordinate was found. */
  bbox: [number, number, number, number] | null;
  points: number;
  /** FNV-1a (32 bit, hex) of the outline's JSON: equal outlines, equal hash. */
  hash: string;
};

const fnv1a = (text: string): string => {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
};

const isPosition = (value: unknown): value is number[] =>
  Array.isArray(value) &&
  value.length >= 2 &&
  typeof value[0] === "number" &&
  typeof value[1] === "number";

/** Type, box, point count and hash of a GeoJSON geometry, Feature or collection. */
export const summariseOutline = (outline: unknown): OutlineSummary => {
  let west = Infinity;
  let south = Infinity;
  let east = -Infinity;
  let north = -Infinity;
  let points = 0;

  const walk = (value: unknown): void => {
    if (isPosition(value)) {
      const [lon, lat] = value;
      west = Math.min(west, lon);
      east = Math.max(east, lon);
      south = Math.min(south, lat);
      north = Math.max(north, lat);
      points += 1;
      return;
    }
    if (Array.isArray(value)) {
      value.forEach(walk);
      return;
    }
    if (value && typeof value === "object") {
      Object.values(value as Record<string, unknown>).forEach(walk);
    }
  };
  walk(outline);

  const type =
    outline && typeof outline === "object" && typeof (outline as { type?: unknown }).type === "string"
      ? ((outline as { type: string }).type)
      : null;
  return {
    summarised: true,
    type,
    bbox: points ? [west, south, east, north] : null,
    points,
    hash: fnv1a(JSON.stringify(outline) ?? ""),
  };
};

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * The search as an error record keeps it: the area's outline replaced by its
 * summary (a box query is kept as it is), and the whole cut to
 * MAX_QUERY_CHARS as text when it is still longer. Never throws.
 */
export const compactSpotQuery = (spotQuery: unknown): unknown => {
  if (!isObject(spotQuery)) return spotQuery;
  let compact: Record<string, unknown> = spotQuery;
  const area = spotQuery.area;
  if (isObject(area) && area.geometry !== undefined && area.geometry !== null) {
    const geometry = area.geometry;
    compact = {
      ...spotQuery,
      area: {
        ...area,
        geometry: isObject(geometry) && geometry.summarised === true ? geometry : summariseOutline(geometry),
      },
    };
  }
  let json: string;
  try {
    json = JSON.stringify(compact);
  } catch {
    return { clipped: true, json: "" };
  }
  if (json.length <= MAX_QUERY_CHARS) return compact;
  return { clipped: true, chars: json.length, json: `${json.slice(0, MAX_QUERY_CHARS)}…` };
};
