export type MapService = "Google" | "Bing" | "Yandex";

export type MapPlace = {
  lat: number;
  lng: number;
  /** The map's zoom, used when there is no name to search for. */
  zoom: number;
  /** OSM tags of the feature: `name` and the `addr:*` keys are used. */
  tags?: Record<string, unknown>;
};

// Close enough to show the place's own listing next to the point.
const PLACE_ZOOM = 17;

const text = (value: unknown) =>
  typeof value === "string" ? value.trim() : "";

/** "Name, Street 1, City" from a feature's tags; empty without a name. */
export const placeQuery = (tags: Record<string, unknown> = {}): string => {
  const name = text(tags.name);
  if (!name) return "";
  const street = [text(tags["addr:street"]), text(tags["addr:housenumber"])]
    .filter(Boolean)
    .join(" ");
  const city = text(tags["addr:city"]);
  return [name, street, city].filter(Boolean).join(", ");
};

/**
 * The link that opens a result in another map. Google opens the place itself
 * when the feature has a name: a search for the name (and address) around the
 * point, instead of a bare coordinate pin that shows no business (TF, Berlin).
 */
export const mapServiceUrl = (service: MapService, place: MapPlace): string => {
  const { lat, lng, zoom } = place;
  switch (service) {
    case "Google": {
      const query = placeQuery(place.tags);
      return query
        ? `https://www.google.com/maps/search/${encodeURIComponent(query)}/@${lat},${lng},${PLACE_ZOOM}z`
        : `https://www.google.com/maps?q=${lat},${lng}&z=${zoom}`;
    }
    case "Bing":
      return `https://www.bing.com/maps?cp=${lat}~${lng}&lvl=${zoom}&sp=point.${lat}_${lng}_Marker`;
    case "Yandex":
      return `https://yandex.com/maps/?ll=${lng},${lat}&z=${zoom}&pt=${lng},${lat},comma`;
  }
};
