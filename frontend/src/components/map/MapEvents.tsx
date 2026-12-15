import { useCallback, useEffect, useRef } from "react";
import { useMap } from "react-leaflet";

import { searchBox } from "@/lib/mapBounds";
import { bindMapListeners } from "@/lib/mapListeners";
import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

const MapEvents = () => {
  const setBounds = useMapStore((state) => state.setBounds);
  const setMapZoom = useMapStore((state) => state.setMapZoom);
  const bounds = useMapStore((state) => state.bounds);
  const view = useGlobalStore((state) => state.view);
  const searchArea = useSpotQueryStore((state) => state.spotQuery.area.type);
  const setSearchAreaBBox = useSpotQueryStore(
    (state) => state.setSearchAreaBBox
  );

  const map = useMap();

  const prevBoundsRef = useRef<[number, number][] | undefined>(undefined);

  const updateBounds = useCallback(() => {
    if (view !== "map") return;
    const mapBounds = map.getBounds();

    if (
      mapBounds.getSouthWest().lat === mapBounds.getNorthEast().lat ||
      mapBounds.getSouthWest().lng === mapBounds.getNorthEast().lng
    )
      return;

    setBounds([
      [mapBounds.getSouthWest().lat, mapBounds.getSouthWest().lng],
      [mapBounds.getNorthEast().lat, mapBounds.getNorthEast().lng],
    ]);
  }, [map, setBounds, view]);

  const updateZoom = useCallback(() => {
    setMapZoom(map.getZoom());
  }, [map, setMapZoom]);

  useEffect(() => {
    updateZoom();
    updateBounds();
    // The cleanup removes the very listeners it added; new arrow functions
    // in map.off removed nothing, so listeners piled up on every change.
    return bindMapListeners(map, {
      moveend: updateBounds,
      zoomend: updateZoom,
    });
  }, [map, updateBounds, updateZoom]);

  useEffect(() => {
    if (
      JSON.stringify(prevBoundsRef.current) !== JSON.stringify(bounds) &&
      view === "map"
    ) {
      prevBoundsRef.current = bounds;
      map.flyToBounds(bounds);
    }
  }, [bounds, map, view]);

  useEffect(() => {
    if (searchArea === "bbox") {
      try {
        setSearchAreaBBox(searchBox(bounds));
      } catch (e) {}
    }
  }, [bounds, searchArea, setSearchAreaBBox]);

  return null;
};

export default MapEvents;
