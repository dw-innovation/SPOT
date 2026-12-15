"use client";

import React from "react";
import { CircleMarker, Pane } from "react-leaflet";

import { heatPoints } from "@/lib/interface36";
import useResultsStore from "@/stores/useResultsStore";

/**
 * The density of the results: every result adds a soft translucent disc, so places where
 * many results lie close together show a stronger colour. Drawn from the shown results only, under
 * the points, and it takes no clicks.
 */
const HeatLayer = () => {
  const show = useResultsStore((state) => state.showHeatmap);
  const geoJSON = useResultsStore((state) => state.geoJSON);
  if (!show || !geoJSON) return null;
  return (
    // Above the polygons and lines (400), below the points (500).
    <Pane name="heat" style={{ zIndex: 450, pointerEvents: "none" }}>
      {heatPoints(geoJSON).map(([lat, lng], i) => (
        <CircleMarker
          key={i}
          center={[lat, lng]}
          radius={22}
          interactive={false}
          pathOptions={{ stroke: false, fillColor: "#e8452c", fillOpacity: 0.1 }}
        />
      ))}
    </Pane>
  );
};

export default HeatLayer;
