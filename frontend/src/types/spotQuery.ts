import type { Geometry, MultiPolygon, Polygon } from "geojson";

export type LogicOperator = "and" | "or";

export interface LogicFilter {
  and?: FilterNode[];
  or?: FilterNode[];
}

export type Filter = {
  key: string;
  value: string;
  operator: "=" | "<" | ">" | "~";
  name?: string;
};

export type FilterNode = Filter | LogicFilter;

/** imr.v2: limits on the object's own size, and the n biggest / longest / nearest of a set. */
export type Size = {
  min_area?: string;
  max_area?: string;
  min_length?: string;
  max_length?: string;
};

export type Top = {
  n: number;
  by: "area" | "length" | "distance";
  order?: "asc" | "desc";
  /** The id of the node a "distance" is measured to. */
  to?: number;
};

export type Compass =
  | "north"
  | "northeast"
  | "east"
  | "southeast"
  | "south"
  | "southwest"
  | "west"
  | "northwest";

/** imr.v2: finer terms of an edge, as the query API reads them. */
export type EdgeOptions = {
  /** The source lies in this compass direction of the target (distance edges). */
  direction?: Compass;
  /** At least this far apart (distance edges). */
  min_value?: string;
  /** No object of the target is in this relation to the source. */
  negate?: boolean;
  min_count?: number;
  max_count?: number;
};

export type Cluster = {
  id: number;
  filters: FilterNode[];
  type: "cluster";
  minPoints: number;
  maxDistance: string;
  name: string;
  display_name: string;
  size?: Size;
  top?: Top;
};

export type NWR = {
  id: number;
  filters: FilterNode[];
  type: "nwr";
  name: string;
  display_name: string;
  size?: Size;
  top?: Top;
};

export type ContainsRelation = EdgeOptions & {
  id: number;
  source: number;
  target: number;
  type: "contains";
};

export type DistanceRelation = EdgeOptions & {
  source: number;
  target: number;
  type: "distance";
  value: string;
};

/** imr.v2: the two objects meet or cross (a street and the river it crosses); no direction. */
export type IntersectsRelation = EdgeOptions & {
  source: number;
  target: number;
  type: "intersects";
};

export type Edge = ContainsRelation | DistanceRelation | IntersectsRelation;

export type Node = Cluster | NWR;

export type Area = {
  type: "area";
  value: string;
  /** imr.v2: only this part of the named place; the query API cuts the outline. */
  part?: Compass | "center";
  geometry?: Polygon | MultiPolygon;
};

export type Bbox = {
  type: "bbox";
  bbox: number[];
};

/** imr.v2: everything within `radius` of a point; `center` ([lon, lat]) once looked up. */
export type Circle = {
  type: "circle";
  value: string;
  radius: string;
  center?: number[];
};

/** imr.v2: everything within `radius` of a line (a road, a river); `geometry` once looked up. */
export type Along = {
  type: "along";
  value: string;
  radius: string;
  geometry?: Geometry;
};

/** imr.v2: several areas at once; an object in any of them is found. */
export type Areas = {
  type: "areas";
  areas: (Area | Circle | Along)[];
};

export type SearchArea = Area | Bbox | Circle | Along | Areas;

export interface SpotQuery {
  area: SearchArea;
  nodes: (Cluster | NWR)[];
  edges: Edge[];
}
