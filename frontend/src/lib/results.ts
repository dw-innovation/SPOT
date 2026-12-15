/**
 * What a search found, in words: the count per object and whether the query
 * API cut a set at its limit. The query API answers with
 * `sets.stats` (rows per set) and, when a set had more rows than its limit
 * (`MAX_NODES_PER_SET`, 500), a `maxNodesExceeded` warning naming the sets;
 * only the first rows of such a set reach the map.
 */

export type SetCount = {
  name: string;
  count: number;
  /** The set had more results than the map shows. */
  truncated: boolean;
};

export type ResultsSummary = {
  sets: SetCount[];
  total: number;
  /** The query API's limit per set, when a set was cut. */
  limit: number | null;
};

type QueryWarning = { type?: unknown; sets?: unknown; message?: unknown };

const truncationOf = (warnings: unknown) => {
  const list: QueryWarning[] = Array.isArray(warnings) ? warnings : [];
  const cut = list.filter((w) => w?.type === "maxNodesExceeded");
  const sets = new Set(
    cut.flatMap((w) => (Array.isArray(w.sets) ? w.sets.map(String) : []))
  );
  const limits = cut
    // The limit is only in the warning's text ("... maximum of 500 ..."), not in a field.
    .map((w) => /maximum of (\d+)/.exec(String(w.message ?? ""))?.[1])
    .filter(Boolean)
    .map(Number);
  return { sets, limit: limits.length ? Math.min(...limits) : null };
};

/** The summary of a `/run-spot-query` answer. */
export const summarizeResults = (data: {
  sets?: { distinct_sets?: unknown; stats?: unknown };
  warnings?: unknown;
}): ResultsSummary => {
  const stats =
    data?.sets?.stats && typeof data.sets.stats === "object"
      ? (data.sets.stats as Record<string, unknown>)
      : {};
  const { sets: truncatedSets, limit } = truncationOf(data?.warnings);
  const names = Array.from(
    new Set([...Object.keys(stats), ...Array.from(truncatedSets)])
  );
  const sets = names.map((name) => ({
    name,
    count: Number(stats[name]) || 0,
    truncated: truncatedSets.has(name),
  }));
  return {
    sets,
    total: sets.reduce((sum, set) => sum + set.count, 0),
    limit: truncatedSets.size ? (limit ?? Math.max(...sets.map((s) => s.count))) : null,
  };
};

const countText = (set: SetCount) =>
  `${set.truncated ? "more than " : ""}${set.count.toLocaleString("en")} ${set.name}`;

/** One line for the panel, e.g. "Found 12 cafe and 30 pharmacy." */
export const foundLine = (summary: ResultsSummary): string | null => {
  if (!summary.sets.length) return null;
  const parts = summary.sets.map(countText);
  const list =
    parts.length === 1
      ? parts[0]
      : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
  return `Found ${list}.`;
};

/** The warning when a set was cut, or null. */
export const truncationLine = (summary: ResultsSummary): string | null => {
  const cut = summary.sets.filter((set) => set.truncated);
  if (!cut.length) return null;
  const names = cut.map((set) => set.name).join(", ");
  const limit = summary.limit ?? cut[0].count;
  return `The map shows only the first ${limit.toLocaleString("en")} results of ${names}: there are more. Search a smaller area or add a condition to see them all.`;
};
