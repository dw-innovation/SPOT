import tokml from "@jlandrum/tokml";
import { area } from "@turf/turf";
import { type ClassValue, clsx } from "clsx";
import {
  FeatureCollection,
  GeoJsonProperties,
  Geometry,
  MultiPolygon,
  Polygon,
} from "geojson";
import { LatLngLiteral } from "leaflet";
import _ from "lodash";
import { twMerge } from "tailwind-merge";

import usePersistedStore from "@/stores/usePersistedStore";
import useResultsStore from "@/stores/useResultsStore";
import { Node, SpotQuery } from "@/types/spotQuery";
import { Set as ResultSet } from "@/types/stores/ResultsStore.interface";

import { rawTagsGeoJSON } from "./interface36";
import { summarizeResults } from "./results";
import { searchAreaShape } from "./searchArea";
import { assignSetColors } from "./setColors";

export const cn = (...inputs: ClassValue[]) => {
  return twMerge(clsx(inputs));
};

export const saveResultsToFile = (format: "geojson" | "kml" | "geojson-tags") => {
  let fileData = "";
  const geojson = useResultsStore.getState().geoJSON;

  if (!geojson) return;

  const cleanedGeoJSON = cleanGeoJSON(geojson);

  if (format === "geojson-tags") {
    // The raw OSM tags as properties of their own, for GIS tools.
    fileData = JSON.stringify(rawTagsGeoJSON(geojson));
  } else if (format === "geojson") {
    fileData = JSON.stringify(cleanedGeoJSON);
  } else {
    const kml = tokml(cleanedGeoJSON);
    fileData = kml;
  }
  const blob = new Blob([fileData], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.download = format === "geojson-tags" ? "export-tags.geojson" : `export.${format}`;
  link.href = url;
  link.click();
};

// A copy of the results without the properties only the map uses. The live
// results stay as they are: the map and its popups still read them.
export const cleanGeoJSON = (
  geoJSON: FeatureCollection<Geometry, GeoJsonProperties>
): FeatureCollection<Geometry, GeoJsonProperties> => {
  const propsToRemove = [
    "center",
    "primary_osm_ids",
    "primitive_type",
    "set_name",
  ];

  return {
    ...geoJSON,
    features: geoJSON.features.map((feature) => ({
      ...feature,
      properties: _.omit(feature.properties, propsToRemove),
    })),
  };
};

export const createGoogleMapsEmbedUrl = (coordinates: LatLngLiteral) => {
  if (!coordinates) {
    return undefined;
  }

  const baseUrl = "https://www.google.com/maps/embed/v1/streetview";
  const coordinatesString = `${String(coordinates.lat)},${String(
    coordinates.lng
  )}`;
  const url = `${baseUrl}?key=${process.env.NEXT_PUBLIC_GOOGLE_MAPS_API_KEY}&location=${coordinatesString}`;

  return url;
};

export const checkInputType = (input: string): "address" | "coordinates" => {
  // DMS (Degrees, Minutes, Seconds) format: 40° 26' 46" N 79° 58' 56" W
  const dmsRegex =
    /^(\d{1,3}°\s\d{1,2}'\s\d{1,2}(\.\d+)?["]\s[N|S])\s+(\d{1,3}°\s\d{1,2}'\s\d{1,2}(\.\d+)?["]\s[E|W])$/;

  // DM (Degrees, Minutes) format: 40° 26.767' N 79° 58.933' W
  const dmRegex =
    /^(\d{1,3}°\s\d{1,2}(\.\d+)?'\s[N|S])\s+(\d{1,3}°\s\d{1,2}(\.\d+)?'\s[E|W])$/;

  // DD (Decimal Degrees) format: 40.446195, -79.948862
  const ddRegex = /^(-?\d{1,3}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)$/;

  if (dmsRegex.test(input) || dmRegex.test(input) || ddRegex.test(input)) {
    return "coordinates";
  }

  return "address";
};

export const calculateSurface = (polgyon: Polygon | MultiPolygon): number => {
  if (polgyon.type !== "Polygon" && polgyon.type !== "MultiPolygon") {
    return 0;
  }
  return Math.round(area(polgyon) / 1000000);
};

type PrefixKeys<Obj extends Record<string, any>, Prefix extends string> = {
  [K in keyof Obj as `${Prefix}${Capitalize<string & K>}`]: Obj[K];
};

export const prefixKeys = <
  Obj extends Record<string, any>,
  Prefix extends string
>(
  obj: Obj,
  prefix: Prefix
): PrefixKeys<Obj, Prefix> => {
  return Object.fromEntries(
    Object.entries(obj).map(([key, value]) => [
      `${prefix}${key.charAt(0).toUpperCase()}${key.slice(1)}`,
      value,
    ])
  ) as PrefixKeys<Obj, Prefix>;
};

export const capitalize = (str: string) =>
  str
    .toLowerCase()
    .split(" ")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");

// `area` is the search area the query was sent with: the map draws it rather
// than the query API's echo, which RESPONSE_AREA=summary leaves out.
export const setResults = (data: any, area?: SpotQuery["area"]) => {
  const state = useResultsStore.getState();
  const {
    clearGeoJSON,
    clearSets,
    clearSpots,
    setGeoJSON,
    setSets,
    setSearchArea,
    setSpots,
    setSummary,
  } = state;

  clearGeoJSON();
  clearSets();
  clearSpots();

  const existingSets = state.sets;
  const names: string[] = data.sets.distinct_sets.map(String);
  const colors = assignSetColors(names, existingSets);

  const newSets: ResultSet[] = names.map((setName, index) => ({
    id: String(index),
    name: setName,
    display_name: setName,
    visible: true,
    highlighted: false,
    fillColor: colors[index],
  }));

  setSets(newSets);

  setGeoJSON(data.results);
  setSummary(summarizeResults(data));
  const shape = searchAreaShape(area, data.area);
  if (shape) setSearchArea(shape as unknown as FeatureCollection);
  setSpots(data.spots);
};

export const expSlider = (
  value: number,
  min: number,
  max: number,
  scale: number = 0.8
): number => {
  const base = Math.pow(max / min, 1 / ((max - min) * scale));
  const expTerm = Math.pow(base, (value - min) * scale) * min;
  return Math.round(expTerm);
};

export const logSlider = (
  value: number,
  min: number,
  max: number,
  scale: number = 0.8
) => {
  const base = Math.pow(max / min, 1 / ((max - min) * scale));
  return Math.round(Math.log(value / min) / (Math.log(base) * scale) + min);
};

export const trackAction = async (
  category: string,
  action?: string,
  value?: string
) => {
  type MatomoParams = {
    idsite: string | undefined;
    rec: number;
    rand: number;
    res: string;
    ua: string;
    url: string;
    e_c: string;
    e_a?: string;
    e_n?: string;
  };
  // Off unless the user switched analytics on, and never without a
  // configured Matomo. Events carry fixed names only, never what the user
  // typed or which places they looked at (tests/unit/tracking.test.ts).
  const trackingEnabled = usePersistedStore.getState().trackingEnabled;
  if (!trackingEnabled || !process.env.NEXT_PUBLIC_MATOMO_URL) return;

  const params: MatomoParams = {
    idsite: process.env.NEXT_PUBLIC_MATOMO_SITE_ID,
    rec: 1,
    url: process.env.NEXT_PUBLIC_SITE_URL || "",
    rand: Math.floor(Math.random() * 10000000),
    res: `${window?.screen?.availWidth}x${window?.screen?.availHeight}`,
    ua: window?.navigator?.userAgent,
    e_c: category,
  };

  if (action) params.e_a = action;
  if (value) params.e_n = value;

  const searchParams = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined) searchParams.set(key, String(value));
  });

  await fetch(`${process.env.NEXT_PUBLIC_MATOMO_URL}?${searchParams}`).catch(() => undefined);
};

export const createMailtoLink = ({
  to,
  cc,
  bcc,
  subject,
  body,
}: {
  to: string;
  cc?: string;
  bcc?: string;
  subject?: string;
  body?: string;
}) => {
  let link = `mailto:${encodeURIComponent(to)}`;

  const params = [];

  if (cc) params.push(`cc=${encodeURIComponent(cc)}`);
  if (bcc) params.push(`bcc=${encodeURIComponent(bcc)}`);
  if (subject) params.push(`subject=${encodeURIComponent(subject)}`);
  if (body) params.push(`body=${encodeURIComponent(body)}`);

  if (params.length > 0) {
    link += `?${params.join("&")}`;
  }

  return link;
};

export const insertBBox = (
  spotQuery: SpotQuery,
  bounds: number[]
): SpotQuery => ({
  ...spotQuery,
  area: {
    type: "bbox",
    bbox: bounds,
  },
});

export const findNameById = (id: number, nodes: Node[]) => {
  const node = nodes.find((node) => node.id === id);
  return node ? node.name : "";
};
