import { ApiError } from "@/lib/apiErrors";
import { tagsOf } from "@/lib/interface36";
import { placeQuery } from "@/lib/mapLinks";
import { summarizeResults } from "@/lib/results";

/**
 * What the last search found, in the few fields the chat gets with the next
 * message: counts, a cut, the area's size and the counts of a
 * refused large area, and up to five examples (name and address of OSM
 * objects, public data). The chat reads it as data to answer questions about
 * the results and to say why nothing was found; it is never logged there.
 */
export type ChatSearchResult = {
  status: "found" | "empty" | "truncated" | "refused" | "error";
  total: number;
  sets?: { name: string; count: number; truncated: boolean }[];
  limit?: number;
  areaKm2?: number;
  counts?: Record<string, number>;
  detail?: string;
  examples?: { set?: string; label: string }[];
};

export const MAX_EXAMPLES = 5;
const MAX_LABEL = 160;
const MAX_DETAIL = 400;

/** "Name, Street 1, City" of the first named features, at most one more per set than the first. */
export const examplesOf = (features: unknown): ChatSearchResult["examples"] => {
  const list = Array.isArray(features) ? features : [];
  const out: NonNullable<ChatSearchResult["examples"]> = [];
  for (const feature of list) {
    const properties = (feature as { properties?: Record<string, unknown> })?.properties;
    const label = placeQuery(tagsOf(properties ?? null));
    if (!label) continue;
    const set = typeof properties?.set_name === "string" ? properties.set_name : undefined;
    out.push({ ...(set ? { set } : {}), label: label.slice(0, MAX_LABEL) });
    if (out.length >= MAX_EXAMPLES) break;
  }
  return out;
};

const numberRecord = (value: unknown): Record<string, number> | undefined => {
  if (!value || typeof value !== "object") return undefined;
  const entries = Object.entries(value as Record<string, unknown>)
    .filter(([, count]) => typeof count === "number" && Number.isFinite(count))
    .slice(0, 10) as [string, number][];
  return entries.length ? Object.fromEntries(entries) : undefined;
};

/** The chat's view of a `/run-spot-query` answer. */
export const searchResultOf = (data: {
  results?: { features?: unknown };
  sets?: { distinct_sets?: unknown; stats?: unknown };
  warnings?: unknown;
  counted?: { areaKm2?: unknown; counts?: unknown };
}): ChatSearchResult => {
  const summary = summarizeResults(data);
  const features = data.results?.features;
  const shown = Array.isArray(features) ? features.length : summary.total;
  const cut = summary.sets.some((set) => set.truncated);
  const areaKm2 = typeof data.counted?.areaKm2 === "number" ? data.counted.areaKm2 : undefined;
  const counts = numberRecord(data.counted?.counts);
  return {
    status: shown === 0 ? "empty" : cut ? "truncated" : "found",
    total: summary.total || shown,
    sets: summary.sets.slice(0, 10),
    ...(summary.limit ? { limit: summary.limit } : {}),
    ...(areaKm2 !== undefined ? { areaKm2 } : {}),
    ...(counts ? { counts } : {}),
    examples: examplesOf(features),
  };
};

/** The chat's view of a search that failed: a refused large area (with the counts in the reason) or another error. */
export const searchErrorOf = (error: unknown): ChatSearchResult => {
  const apiError = error instanceof ApiError ? error : null;
  const type = apiError?.errorType ?? "unknownError";
  return {
    status: type === "areaExceedsLimit" ? "refused" : "error",
    total: 0,
    detail: `${type}${apiError?.detail ? `: ${apiError.detail}` : ""}`.slice(0, MAX_DETAIL),
  };
};

/**
 * What the route passes on to the chat: only the known fields, bounded, so
 * a forged body cannot carry anything else (the chat checks them again).
 */
export const cleanSearchResult = (raw: unknown): ChatSearchResult | undefined => {
  if (!raw || typeof raw !== "object") return undefined;
  const r = raw as Record<string, unknown>;
  const statuses = ["found", "empty", "truncated", "refused", "error"];
  if (typeof r.status !== "string" || !statuses.includes(r.status)) return undefined;
  const total = typeof r.total === "number" && Number.isFinite(r.total) ? Math.max(0, Math.trunc(r.total)) : 0;
  const sets = Array.isArray(r.sets)
    ? r.sets.slice(0, 10).flatMap((set) => {
        const s = set as Record<string, unknown>;
        return typeof s?.name === "string" && typeof s.count === "number"
          ? [{ name: s.name.slice(0, 120), count: Math.trunc(s.count), truncated: s.truncated === true }]
          : [];
      })
    : undefined;
  const examples = Array.isArray(r.examples)
    ? r.examples.slice(0, MAX_EXAMPLES).flatMap((item) => {
        const e = item as Record<string, unknown>;
        return typeof e?.label === "string"
          ? [{ ...(typeof e.set === "string" ? { set: e.set.slice(0, 120) } : {}), label: e.label.slice(0, MAX_LABEL) }]
          : [];
      })
    : undefined;
  return {
    status: r.status as ChatSearchResult["status"],
    total,
    ...(sets?.length ? { sets } : {}),
    ...(typeof r.limit === "number" ? { limit: Math.trunc(r.limit) } : {}),
    ...(typeof r.areaKm2 === "number" ? { areaKm2: r.areaKm2 } : {}),
    ...(numberRecord(r.counts) ? { counts: numberRecord(r.counts) } : {}),
    ...(typeof r.detail === "string" ? { detail: r.detail.slice(0, MAX_DETAIL) } : {}),
    ...(examples?.length ? { examples } : {}),
  };
};
