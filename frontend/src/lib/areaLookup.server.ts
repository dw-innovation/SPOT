// Area lookups go through the app's server: the browser called
// Nominatim itself, with the full outlines, no limit and no identification.
// Here every lookup is cached (1 hour, 500 names), the app waits at least a
// second between two calls to Nominatim (its usage policy), and it says who
// it is in the User-Agent.

type Env = Record<string, string | undefined>;

export const nominatimUrl = (env: Env = process.env) =>
  env.NOMINATIM_API?.trim() || env.NEXT_PUBLIC_NOMINATIM_API?.trim() || "";

export const USER_AGENT = "spot-frontend/1.0 (+https://findthatspot.io)";
const CACHE_MS = 60 * 60_000;
const CACHE_SIZE = 500;
export const MIN_GAP_MS = 1_000;
export const MAX_QUERY_CHARS = 300;

const cache = new Map<string, { at: number; body: unknown }>();
let lastCall = 0;
let queue: Promise<void> = Promise.resolve();

/** Waits until a second has passed since the last call to Nominatim (per server instance). */
const takeTurn = (now: () => number, sleep: (ms: number) => Promise<void>) => {
  const turn = queue.then(async () => {
    const wait = lastCall + MIN_GAP_MS - now();
    if (wait > 0) await sleep(wait);
    lastCall = now();
  });
  // A failed turn must not block the callers queued behind it.
  queue = turn.catch(() => undefined);
  return turn;
};

export class AreaLookupError extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
  }
}

type LookupOptions = { env?: Env; now?: () => number; sleep?: (ms: number) => Promise<void> };

/** A search of Nominatim: cached for an hour, paced to one call a second, with the app's User-Agent. */
const search = async (
  q: string,
  extra: Record<string, string>,
  cacheKey: string,
  {
    env = process.env,
    now = Date.now,
    sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)),
  }: LookupOptions
): Promise<unknown> => {
  const name = q.trim();
  if (!name || name.length > MAX_QUERY_CHARS) throw new AreaLookupError("badQuery", 400);
  const base = nominatimUrl(env);
  if (!base) throw new AreaLookupError("geocoderNotConfigured", 503);

  const key = `${cacheKey}${name.toLowerCase()}`;
  const hit = cache.get(key);
  if (hit && now() - hit.at < CACHE_MS) return hit.body;

  await takeTurn(now, sleep);
  const params = new URLSearchParams({ q: name, format: "json", "accept-language": "en", ...extra });
  const response = await fetch(`${base}?${params}`, { headers: { "User-Agent": USER_AGENT } });
  if (!response.ok) throw new AreaLookupError("geocoderFailed", 502);
  const body = await response.json();

  cache.set(key, { at: now(), body });
  // A Map iterates in insertion order, so the first key is the oldest entry.
  if (cache.size > CACHE_SIZE) cache.delete(cache.keys().next().value as string);
  return body;
};

/** Nominatim's answer for an area name (outlines and address details), cached. */
export const lookupAreas = (q: string, options: LookupOptions = {}): Promise<unknown> =>
  search(q, { polygon_geojson: "1", addressdetails: "1" }, "", options);

type NominatimHit = {
  osm_type?: string;
  osm_id?: number;
  lat?: string;
  lon?: string;
  boundingbox?: string[];
  display_name?: string;
  name?: string;
  type?: string;
  importance?: number;
};

/**
 * Places in the shape /api/geocode answers with (MapTiler's features), from Nominatim: the box, the centre and the
 * name of each hit, without outlines. For GEOCODER=nominatim, where no MapTiler key is wanted.
 */
export const lookupPlaces = async (q: string, options: LookupOptions = {}) => {
  const hits = (await search(q, { limit: "10" }, "place:", options)) as NominatimHit[];
  return (Array.isArray(hits) ? hits : []).flatMap((hit, index) => {
    // Nominatim's boundingbox is [south, north, west, east] as strings.
    const [south, north, west, east] = (hit.boundingbox ?? []).map(Number);
    const lat = Number(hit.lat);
    const lon = Number(hit.lon);
    if (![south, north, west, east, lat, lon].every(Number.isFinite)) return [];
    return [
      {
        id: `nominatim.${hit.osm_type ?? "x"}.${hit.osm_id ?? index}`,
        type: "Feature" as const,
        geometry: { type: "Point" as const, coordinates: [lon, lat] },
        center: [lon, lat] as [number, number],
        bbox: [west, south, east, north] as [number, number, number, number],
        place_name: hit.display_name ?? "",
        place_name_en: hit.display_name ?? "",
        place_type: [hit.type ?? "place"],
        text: hit.name || (hit.display_name ?? "").split(",")[0],
        relevance: hit.importance ?? 0,
        properties: {},
      },
    ];
  });
};

/** For tests. */
export const resetAreaLookupForTests = () => {
  cache.clear();
  lastCall = 0;
  queue = Promise.resolve();
};
