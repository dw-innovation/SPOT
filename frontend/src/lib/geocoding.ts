import { booleanPointInPolygon, point } from "@turf/turf";

import { NominatimArea, NominatimPlace } from "@/types/nominatim";

/**
 * From Nominatim's answers for an area name to the search areas the user can
 * pick from (`NamedArea.tsx`), most likely first.
 *
 * - Only outlines can be a search area: points and lines are left out.
 * - A settlement Nominatim knows only as a point (Athens in Greece is a
 *   `place=city` node, not linked to its boundary) would vanish that way and
 *   leave the places of the same name elsewhere, or nothing ("Athens,
 *   Greece"). When such a point ranks above every outline, its outline is
 *   looked up once more by the next part of its address and the country
 *   ("Municipality of Athens, Greece"), and kept in the point's place when it
 *   contains the point.
 * - A name that ends in a country ("Athens, Greece") keeps only the
 *   candidates in that country, when Nominatim gave the countries
 *   (`addressdetails=1`) and at least one candidate is there.
 */

/** Outlines; the rest cannot be a search area. */
export const isArea = (place: NominatimPlace): place is NominatimArea =>
  place.geojson?.type === "Polygon" || place.geojson?.type === "MultiPolygon";

/** Nominatim's classes of a point that stands for a settlement or district. */
const SETTLEMENT_CLASSES = new Set(["place", "boundary"]);

/** At most this many points get a second lookup per name. */
export const MAX_FOLLOW_UPS = 2;

const fold = (text: string | undefined | null) =>
  (text ?? "").normalize("NFC").trim().toLocaleLowerCase("en");

const displayParts = (place: NominatimPlace) =>
  (place.display_name ?? "")
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);

/**
 * The second lookup for a settlement point: the first part of its address
 * after its own name that is not a postcode, and its country. Null for an
 * outline, a point that is not a settlement, or an address too short to have
 * such a part.
 */
export const followUpQuery = (place: NominatimPlace): string | null => {
  if (isArea(place) || !SETTLEMENT_CLASSES.has(place.class)) return null;
  const parts = displayParts(place);
  if (parts.length < 3) return null;
  const country = parts[parts.length - 1];
  const name = fold(place.name || parts[0]);
  const next = parts
    .slice(1, -1)
    .find((part) => !/\d/.test(part) && fold(part) !== name);
  return next ? `${next}, ${country}` : null;
};

const containsPoint = (area: NominatimArea, place: NominatimPlace) => {
  const lon = Number(place.lon);
  const lat = Number(place.lat);
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return false;
  try {
    return booleanPointInPolygon(point([lon, lat]), area.geojson);
  } catch {
    return false;
  }
};

/** The country a candidate lies in, as Nominatim names it. */
const countriesOf = (place: NominatimPlace): string[] => {
  const parts = displayParts(place);
  return [
    place.address?.country,
    place.address?.country_code,
    // Without address details, the last part of the display name is the country.
    place.address ? undefined : parts[parts.length - 1],
  ]
    .filter((value): value is string => !!value)
    .map(fold);
};

/**
 * Keeps the candidates in the country a name ends with ("Athens, Greece"),
 * or all of them when none is there or the name names no country.
 */
export const inCountry = <T extends NominatimPlace>(
  query: string,
  candidates: T[]
): T[] => {
  const parts = query.split(",").map(fold).filter(Boolean);
  if (parts.length < 2) return candidates;
  const wanted = parts[parts.length - 1];
  const kept = candidates.filter((c) => countriesOf(c).includes(wanted));
  return kept.length ? kept : candidates;
};

const key = (place: NominatimPlace) => `${place.osm_type}/${place.osm_id}`;

/**
 * The search areas for an area name, most likely first. `search` makes the
 * second lookup of a settlement point (the same request as the first).
 */
export const areaCandidates = async (
  query: string,
  results: NominatimPlace[],
  search: (q: string) => Promise<NominatimPlace[]>
): Promise<NominatimArea[]> => {
  const firstArea = results.findIndex(isArea);
  const leading = firstArea === -1 ? results : results.slice(0, firstArea);

  const resolved: NominatimArea[] = [];
  let followUps = 0;
  for (const place of leading) {
    const followUp = followUpQuery(place);
    if (!followUp || followUps >= MAX_FOLLOW_UPS) continue;
    followUps += 1;
    const answers: NominatimPlace[] = await search(followUp).catch(() => []);
    const outline = answers.filter(isArea).find((a) => containsPoint(a, place));
    if (outline) resolved.push(outline);
  }

  const seen = new Set<string>();
  const candidates = [...resolved, ...results.filter(isArea)].filter((c) => {
    if (seen.has(key(c))) return false;
    seen.add(key(c));
    return true;
  });
  return inCountry(query, candidates);
};

const REGION_KEYS = ["state", "region", "province", "state_district", "county"];

/**
 * A short label for a candidate in the list: its name, what it is
 * (city, county, ...), its region and its country, e.g. "Paris (city),
 * Ile-de-France, France" next to "Paris (county), Ile-de-France, France" and
 * "Paris (city), Texas, United States". Nominatim's display name lists every
 * part of the address, so places of one name differed only at the end of a
 * long line. Without address details, the display name.
 */
export const candidateLabel = (place: NominatimPlace): string => {
  const parts = displayParts(place);
  const address = place.address;
  if (!address) return place.display_name ?? "";
  const name = place.name || parts[0] || "";
  const kind = (place.addresstype || place.type || "").replace(/_/g, " ");
  const region = REGION_KEYS.map((key) => address[key]).find(
    (value) => value && fold(value) !== fold(name)
  );
  const country = address.country && fold(address.country) !== fold(name) ? address.country : undefined;
  // Nominatim uses "yes" as the type of an untyped object; it says nothing, so it is left out.
  const head = kind && kind !== "yes" ? `${name} (${kind})` : name;
  return [head, region, country].filter(Boolean).join(", ");
};
