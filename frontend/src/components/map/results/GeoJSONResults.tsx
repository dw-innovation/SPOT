"use client";

import { FeatureCollection } from "geojson";
import * as L from "leaflet";
import React, { FC, useEffect, useMemo, useRef } from "react";
import { GeoJSON, GeoJSONProps, Pane } from "react-leaflet";

import { minAreaForZoom, visibleResults } from "@/lib/geoSpatialHelpers";
import useMapZoom from "@/lib/hooks/useMapZoom";
import {
  onEachFeature,
  pointToLayer,
  styleFunction,
} from "@/lib/mapStyleUtils";
import useMapStore from "@/stores/useMapStore";
import useResultsStore from "@/stores/useResultsStore";
import useStreetViewStore from "@/stores/useStreetViewStore";

export type GeoJSONResultsProps = Omit<GeoJSONProps, "data">;

const GeoJSONResults: FC<GeoJSONResultsProps> = (props) => {
  const spots = useResultsStore((state) => state.spots);
  const activeSpot = useMapStore((state) => state.activeSpot);
  const geoJSON = useResultsStore((state) => state.geoJSON);
  const sets = useResultsStore((state) => state.sets);
  const previousClickedLayer = useRef<L.CircleMarker | null>(null);
  const setStreetViewCoordinates = useStreetViewStore(
    (state) => state.setStreetViewCoordinates
  );
  const [spotNodes, setSpotNodes] = React.useState<string[]>([]);

  const mapZoom = useMapZoom();
  const minArea = minAreaForZoom(mapZoom);
  const visibleKey = JSON.stringify(
    sets.filter((set) => set.visible).map((set) => set.name)
  );

  // Rebuilt only when the results, the zoom's step or the visible sets
  // change; a highlight or a zoom within a step restyles the layer in place
  // (the style prop below), instead of rebuilding every feature.
  const deflatedFeatures = useMemo<FeatureCollection | null>(
    () =>
      geoJSON ? visibleResults(geoJSON, minArea, JSON.parse(visibleKey)) : null,
    [geoJSON, minArea, visibleKey]
  );

  // A new layer for new data: react-leaflet's GeoJSON does not take new data.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const stableKey = useMemo(() => Date.now().toString(), [deflatedFeatures]);

  useEffect(() => {
    if (spots && activeSpot) {
      const spot = spots.find((spot) => spot.id === activeSpot);
      if (spot) {
        setSpotNodes(spot.nodes);
      }
    }
  }, [activeSpot, spots]);

  return (
    <>
      <Pane name="points" style={{ zIndex: 500 }} />
      <Pane name="polygons" style={{ zIndex: 400 }} />
      <Pane name="lineStrings" style={{ zIndex: 400 }} />

      {deflatedFeatures ? (
        <GeoJSON
          key={stableKey}
          {...props}
          data={deflatedFeatures}
          pointToLayer={(point, latLng) => pointToLayer(point, latLng, sets)}
          style={(feature) => styleFunction(sets, spotNodes, feature)}
          onEachFeature={(feature, layer) =>
            onEachFeature(
              feature,
              layer,
              setStreetViewCoordinates,
              previousClickedLayer
            )
          }
        />
      ) : null}
    </>
  );
};

export default GeoJSONResults;
