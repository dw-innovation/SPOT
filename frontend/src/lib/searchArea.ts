// The search area the map draws after a search: the frontend's own outline
// or box, so the query API can answer without echoing the outline
// (RESPONSE_AREA=summary); its answer is only the fallback.

import { bbox as bboxOf, bboxPolygon, featureCollection, intersect } from "@turf/turf";

import { flexibleAreaShape, isFlexibleArea } from "@/lib/areaResolve";
import { SpotQuery } from "@/types/spotQuery";

type Shape = Record<string, unknown>;

const isBox = (box: unknown): box is number[] =>
  Array.isArray(box) &&
  box.length === 4 &&
  box.every((value) => typeof value === "number" && Number.isFinite(value));

/**
 * A box as a polygon. A box across the date line (west edge east of the east
 * edge, as the map's wrapped bounds give it) is drawn eastwards past 180, the
 * way the map shows it, instead of around the other side of the world.
 */
export const boxShape = (box: number[]): Shape => {
  const [west, south, rawEast, north] = box;
  const east = rawEast < west ? rawEast + 360 : rawEast;
  return {
    type: "Feature",
    geometry: {
      type: "Polygon",
      coordinates: [
        [
          [west, south],
          [east, south],
          [east, north],
          [west, north],
          [west, south],
        ],
      ],
    },
    properties: {},
  };
};

const outline = (geometry: unknown): Shape | null => {
  if (typeof geometry === "string") {
    try {
      return outline(JSON.parse(geometry));
    } catch {
      return null;
    }
  }
  return geometry && typeof geometry === "object" ? (geometry as Shape) : null;
};

/**
 * The part of a named place the search covers ("the north of Hamburg"): the same window of the outline's
 * bounding box the query API cuts it to (a half, a quarter, the middle third). The whole outline when the part is
 * unknown or the cut is empty, so the map never shows less than was searched.
 */
export const cutAreaPart = (shape: Shape | null, part: string | undefined): Shape | null => {
  if (!shape || !part) return shape;
  try {
    const feature = (shape.type === "Feature" ? shape : { type: "Feature", geometry: shape, properties: {} }) as never;
    const [west, south, east, north] = bboxOf(feature);
    const midX = (west + east) / 2;
    const midY = (south + north) / 2;
    let window: [number, number, number, number];
    if (part === "center") {
      window = [west + (east - west) / 3, south + (north - south) / 3, west + (2 * (east - west)) / 3, south + (2 * (north - south)) / 3];
    } else if (["north", "south", "east", "west", "northeast", "northwest", "southeast", "southwest"].includes(part)) {
      const [x0, x1] = part.includes("east") ? [midX, east] : part.includes("west") ? [west, midX] : [west, east];
      const [y0, y1] = part.includes("north") ? [midY, north] : part.includes("south") ? [south, midY] : [south, north];
      window = [x0, y0, x1, y1];
    } else {
      return shape;
    }
    const cut = intersect(featureCollection([feature, bboxPolygon(window)] as never));
    return cut ? (cut as unknown as Shape) : shape;
  } catch {
    return shape;
  }
};

/**
 * What to draw as the search area: the outline or box the search was sent
 * with; else what the query API answered (`full`: the outline as JSON text,
 * or the box; `summary`: only the bounds); null when neither has a shape.
 */
export const searchAreaShape = (
  sent: SpotQuery["area"] | undefined,
  answered: unknown
): Shape | null => {
  if (sent?.type === "area" && sent.geometry) return cutAreaPart(outline(sent.geometry), sent.part);
  if (sent?.type === "bbox" && isBox(sent.bbox)) return boxShape(sent.bbox);

  const area = (answered ?? {}) as { type?: string; bbox?: unknown; geometry?: unknown; outline?: unknown };
  // a circle, a band along a line, several areas: the outline the query
  // API searched (`full`), else drawn here from what was sent
  if (isFlexibleArea(sent)) {
    const searched = outline(area.outline);
    if (searched) return searched;
    const drawn = sent ? flexibleAreaShape(sent) : null;
    if (drawn) return drawn as unknown as Shape;
  }
  const drawn = area.type === "area" ? outline(area.geometry) : null;
  if (drawn) return drawn;
  return isBox(area.bbox) ? boxShape(area.bbox) : null;
};
