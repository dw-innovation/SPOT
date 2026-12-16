// The map's bounds as the search box the query API takes (the
// frontend's half).

/** Leaflet's bounds: [[south, west], [north, east]]. */
export type MapBounds = [number, number][];

/** A longitude in [-180, 180]: 190 is -170, -185 is 175; 180 and -180 stay. */
export const wrapLongitude = (longitude: number): number =>
  longitude >= -180 && longitude <= 180
    ? longitude
    : ((((longitude + 180) % 360) + 360) % 360) - 180;

const clampLatitude = (latitude: number): number =>
  Math.min(90, Math.max(-90, latitude));

/**
 * The [west, south, east, north] box of a map view, longitudes in [-180, 180]
 * and latitudes in [-90, 90]. A map panned across the date line has bounds
 * beyond ±180 (170 … 190), which the query API used to refuse; wrapped, such
 * a box has its west edge east of its east edge ([170, …, -170, …]), and the
 * query API searches it as the two boxes on either side of the line. A view
 * 360° wide or more is the whole width.
 */
export const searchBox = (
  bounds: MapBounds
): [number, number, number, number] => {
  const [[south, west], [north, east]] = bounds;
  const s = clampLatitude(south);
  const n = clampLatitude(north);
  if (east - west >= 360) return [-180, s, 180, n];
  let w = wrapLongitude(west);
  let e = wrapLongitude(east);
  // -180 and 180 are the same meridian: a west edge sits at -180, an east edge at 180.
  if (w === 180) w = -180;
  if (e === -180) e = 180;
  return [w, s, e, n];
};

/**
 * The map's view as the chat API's `map_view` wants it, [south, west, north, east] (`images.map_view_box`):
 * the photo's area when the message and the query name none. Only a sane box (`west < east`, no date-line
 * wrap, which the chat API's simple box check does not read) is sent; a view that cannot be read as one plain
 * box is left out, so the chat falls back to asking for a place.
 */
export const chatMapView = (bounds: MapBounds): [number, number, number, number] | null => {
  const [west, south, east, north] = searchBox(bounds);
  return west < east ? [south, west, north, east] : null;
};
