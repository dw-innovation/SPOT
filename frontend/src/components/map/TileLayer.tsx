import React from "react";
import { TileLayer as LeafletTileLayer } from "react-leaflet";
import VectorTileLayer from "react-leaflet-vector-tile-layer";

import { getProtomapsStyle, registerPmtilesProtocol } from "./protomapsStyle";

// Every base map names its sources (the licences of OpenStreetMap, the
// ODbL, and of Protomaps and TomTom ask for it; the map showed none).
export const ATTRIBUTION = {
  osm: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors',
  vector:
    '<a href="https://protomaps.com" target="_blank" rel="noopener noreferrer">Protomaps</a> &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors',
  satellite:
    '&copy; <a href="https://www.tomtom.com/" target="_blank" rel="noopener noreferrer">TomTom</a>; search data &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors',
} as const;

type Props = {
  layerType: "vector" | "satellite" | "osm";
};

const TileLayer = ({ layerType }: Props) => {
  if (layerType === "vector") registerPmtilesProtocol();

  return (
    <>
      {layerType === "osm" && (
        <LeafletTileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution={ATTRIBUTION.osm}
        />
      )}

      {layerType === "vector" && (
        // wrapper types styleUrl as string, but maplibre-gl-leaflet accepts a style object too
        <VectorTileLayer
          styleUrl={getProtomapsStyle() as unknown as string}
          attribution={ATTRIBUTION.vector}
        />
      )}

      {layerType === "satellite" && (
        <LeafletTileLayer
          url={`https://api.tomtom.com/map/1/tile/sat/main/{z}/{x}/{y}.jpg?key=${process.env.NEXT_PUBLIC_TOMTOM_KEY}`}
          attribution={ATTRIBUTION.satellite}
          maxZoom={20}
          minZoom={0}
        />
      )}
    </>
  );
};

export default TileLayer;
