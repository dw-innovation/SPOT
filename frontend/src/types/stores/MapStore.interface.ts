import { LatLngLiteral } from "leaflet";

export default interface MapStoreInterface {
  mapCenter: LatLngLiteral | undefined;
  tilesLayer: "vector" | "satellite" | "osm";
  setTilesLayer: (newLayer: "vector" | "satellite" | "osm") => void;
  mapZoom: number;
  setMapZoom: (mapZoom: number) => void;
  bounds: [number, number][];
  setBounds: (bounds: [number, number][]) => void;
  activeSpot: string | undefined;
  /** The place the chat was asked to show: a marker on the map until the next search or a new chat. */
  focusPoint: { point: [number, number]; label: string } | null;
  setFocusPoint: (focusPoint: { point: [number, number]; label: string } | null) => void;
  setActiveSpot: (activeSpot: string | undefined) => void;
  initialize: (initialData: any) => void;
}
