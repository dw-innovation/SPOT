import * as turf from "@turf/turf";
import type { BBox, Feature, FeatureCollection, Geometry, Point, Position } from "geojson";
import { LatLng } from "leaflet";

import { MINSIZES } from "./const/const";

type BoundingBox = [number, number, number, number];
type Coordinate = [number, number];

type Bounds = {
  _southWest: {
    lat: number;
    lng: number;
  };
  _northEast: {
    lat: number;
    lng: number;
  };
};

export const isPolygonWithinBoundingBox = (
  polygon: [number, number][],
  boundingBox: BBox
): boolean => {
  try {
    if (polygon.length < 3) return true;
    const polygonFeature = turf.polygon([polygon.concat([polygon[0]])]);
    const boundingBoxPolygon = turf.bboxPolygon(boundingBox);

    const isWithin = turf.booleanContains(boundingBoxPolygon, polygonFeature);
    return isWithin;
  } catch (error) {
    console.error(error);
    return false;
  }
};

export const convertBoundsToBboxArray = (bbox: Bounds): number[] => {
  return [
    bbox._southWest.lat,
    bbox._southWest.lng,
    bbox._northEast.lat,
    bbox._northEast.lng,
  ];
};

export const getBoundingBox = (geojson: FeatureCollection): BoundingBox => {
  return turf.bbox(geojson) as BoundingBox;
};

export const expandPolygonByDistance = (
  polygonCoordinates: Coordinate[],
  distance: number
): Coordinate[] => {
  if (distance === 0 || isNaN(distance)) return polygonCoordinates;

  const closedPolygon = polygonCoordinates.concat([polygonCoordinates[0]]);

  const inputPolygon = turf.polygon([closedPolygon]);

  const bufferedPolygon = turf.buffer(inputPolygon, distance, {
    units: "meters",
  });

  const enlargedPolygonCoordinates = bufferedPolygon!.geometry
    .coordinates[0] as Coordinate[];

  return enlargedPolygonCoordinates;
};

export const allFeaturesWithinBoundingBox = (
  geojson: FeatureCollection<Geometry>,
  boundingBox: BBox
): boolean => {
  const boundingBoxPolygon = turf.bboxPolygon(boundingBox);
  let allFeaturesWithin = true;

  turf.featureEach(geojson, (currentFeature) => {
    if (currentFeature.geometry.type === "MultiPolygon") {
      (currentFeature.geometry.coordinates as Position[][][]).forEach(
        (polygonCoordinates) => {
          const polygon = turf.polygon(polygonCoordinates as Position[][]);
          if (!turf.booleanContains(boundingBoxPolygon, polygon)) {
            allFeaturesWithin = false;
          }
        }
      );
    } else {
      if (!turf.booleanContains(boundingBoxPolygon, currentFeature)) {
        allFeaturesWithin = false;
      }
    }
  });

  return allFeaturesWithin;
};

export const getNewBoundingBox = (
  originalBoundingBox: [number, number][],
  newCenter: LatLng
): [number, number][] => {
  const [southWest, northEast] = originalBoundingBox;
  const { lat, lng } = newCenter;

  const latDiff = (northEast[0] - southWest[0]) / 2;
  const lngDiff = (northEast[1] - southWest[1]) / 2;

  const newSouthWest: [number, number] = [lat - latDiff, lng - lngDiff];
  const newNorthEast: [number, number] = [lat + latDiff, lng + lngDiff];

  return [newSouthWest, newNorthEast];
};

export const convertToLatLng = (input: string): LatLng | null => {
  // DMS (Degrees, Minutes, Seconds) format: 40° 26' 46" N 79° 58' 56" W
  const dmsRegex =
    /^(\d{1,3})°\s(\d{1,2})'\s(\d{1,2}(\.\d+)?)["]\s(N|S)\s+(\d{1,3})°\s(\d{1,2})'\s(\d{1,2}(\.\d+)?)["]\s(E|W)$/;

  // DM (Degrees, Minutes) format: 40° 26.767' N 79° 58.933' W
  const dmRegex =
    /^(\d{1,3})°\s(\d{1,2}(\.\d+)?)'\s(N|S)\s+(\d{1,3})°\s(\d{1,2}(\.\d+)?)'\s(E|W)$/;

  // DD (Decimal Degrees) format: 40.446195, -79.948862
  const ddRegex = /^(-?\d{1,3}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)$/;

  let lat: number, lng: number;

  if (dmsRegex.test(input)) {
    const match = input.match(dmsRegex);
    if (!match) return null;

    const [
      ,
      latDeg,
      latMin,
      latSec,
      ,
      latDir,
      lngDeg,
      lngMin,
      lngSec,
      ,
      lngDir,
    ] = match;

    lat =
      parseFloat(latDeg) + parseFloat(latMin) / 60 + parseFloat(latSec) / 3600;
    lng =
      parseFloat(lngDeg) + parseFloat(lngMin) / 60 + parseFloat(lngSec) / 3600;

    if (latDir === "S") lat = -lat;
    if (lngDir === "W") lng = -lng;
  } else if (dmRegex.test(input)) {
    const match = input.match(dmRegex);
    if (!match) return null;

    const [, latDeg, latMin, , latDir, lngDeg, lngMin, , lngDir] = match;

    lat = parseFloat(latDeg) + parseFloat(latMin) / 60;
    lng = parseFloat(lngDeg) + parseFloat(lngMin) / 60;

    if (latDir === "S") lat = -lat;
    if (lngDir === "W") lng = -lng;
  } else if (ddRegex.test(input)) {
    const match = input.match(ddRegex);
    if (!match) return null;

    const [, latStr, lngStr] = match;
    lat = parseFloat(latStr);
    lng = parseFloat(lngStr);
  } else {
    return null;
  }

  return window === undefined ? null : new window.L.LatLng(lat, lng);
};

/**
 * The smallest polygon (in m²) still drawn as an outline at a zoom level;
 * smaller ones are drawn as a dot at their centre. The value only changes at
 * the steps of MINSIZES, so the results layer is rebuilt at those steps and
 * not at every zoom.
 */
export const minAreaForZoom = (zoomLevel: number): number => {
  const minSizeObj = MINSIZES.find((size) => zoomLevel <= size.zoomLevel);
  return minSizeObj
    ? minSizeObj.minArea
    : MINSIZES[MINSIZES.length - 1].minArea;
};

export const deflateByMinArea = (
  geojson: FeatureCollection,
  minSize: number
): FeatureCollection => {
  if (!geojson) return geojson;

  const deflatedGeoJson = geojson.features.map((feature) => {
    if (
      feature.geometry.type === "Polygon" ||
      feature.geometry.type === "MultiPolygon"
    ) {
      const surface = turf.area(feature.geometry);

      if (surface > minSize) return feature;

      const pointFeature: Feature<Point> = {
        ...feature,
        geometry: {
          type: "Point",
          coordinates: feature.properties?.center?.coordinates || [0, 0],
        },
      };

      return pointFeature;
    } else {
      return feature;
    }
  });

  return { ...geojson, features: deflatedGeoJson };
};

/**
 * The results layer's data: the features of the visible sets, small polygons
 * as dots. Depends only on the results, the zoom's step and which sets are
 * visible, so highlighting a set or zooming within a step keeps the layer.
 */
export const visibleResults = (
  geojson: FeatureCollection,
  minArea: number,
  visibleSetNames: string[]
): FeatureCollection => {
  const deflated = deflateByMinArea(geojson, minArea);
  return {
    ...deflated,
    features: deflated.features.filter((feature) =>
      visibleSetNames.includes(feature.properties?.set_name)
    ),
  };
};
