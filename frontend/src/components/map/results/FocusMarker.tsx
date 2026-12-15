import React from "react";
import { CircleMarker, Tooltip } from "react-leaflet";

import useMapStore from "@/stores/useMapStore";

// The place the chat was asked to show: a ring on the map, with its coordinates or name on hover.
const FocusMarker = () => {
  const focusPoint = useMapStore((state) => state.focusPoint);
  if (!focusPoint) return null;
  return (
    <CircleMarker
      center={focusPoint.point}
      radius={9}
      pathOptions={{ color: "#dc2626", weight: 3, fillColor: "#dc2626", fillOpacity: 0.25 }}
    >
      <Tooltip direction="top" offset={[0, -8]}>
        {focusPoint.label}
      </Tooltip>
    </CircleMarker>
  );
};

export default FocusMarker;
