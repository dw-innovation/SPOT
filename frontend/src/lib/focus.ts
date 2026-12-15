import { fetchGeocodeApiData } from "@/lib/apiServices";
import { boundsOfBbox } from "@/lib/interface36";
import useMapStore from "@/stores/useMapStore";

/** A latitude and a longitude in decimal degrees, as the chat writes them in `focus` ("50.935173, 6.953101"). */
export const coordinatesOf = (place: string): [number, number] | null => {
  const match = /^\s*([-+]?\d{1,3}(?:\.\d+)?)\s*[,; ]\s*([-+]?\d{1,3}(?:\.\d+)?)\s*$/.exec(place);
  if (!match) return null;
  const [lat, lng] = [Number(match[1]), Number(match[2])];
  return Math.abs(lat) <= 90 && Math.abs(lng) <= 180 ? [lat, lng] : null;
};

// About 300 m on each side of a point: the streets around it are readable.
const POINT_SPAN_DEG = 0.003;

/** The box shown around one point, [[south, west], [north, east]]. */
export const boundsAroundPoint = ([lat, lng]: [number, number]): [number, number][] => {
  const wide = POINT_SPAN_DEG / Math.max(Math.cos((lat * Math.PI) / 180), 0.1);
  return [
    [lat - POINT_SPAN_DEG, lng - wide],
    [lat + POINT_SPAN_DEG, lng + wide],
  ];
};

/**
 * "Show me Paris" and "show me where 50.93, 6.95 is": the chat only names the place; the map moves
 * there like after a pick in the address box (the same geocoder, the first hit's box) and marks the point.
 * Coordinates need no geocoder. True when the map moved.
 */
export const panToPlace = async (place: string): Promise<boolean> => {
  const point = coordinatesOf(place);
  if (point) {
    useMapStore.getState().setBounds(boundsAroundPoint(point));
    useMapStore.getState().setFocusPoint({ point, label: place });
    return true;
  }
  const features = await fetchGeocodeApiData(place);
  const first = features?.[0];
  const bounds = boundsOfBbox(first?.bbox);
  if (!bounds) return false;
  useMapStore.getState().setBounds(bounds);
  const center = first?.center;
  useMapStore.getState().setFocusPoint(
    Array.isArray(center) && center.length === 2 ? { point: [center[1], center[0]], label: place } : null
  );
  return true;
};
