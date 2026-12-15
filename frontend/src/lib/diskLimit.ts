import type { Db } from "mongodb";

type Env = Record<string, string | undefined>;

// A disk limit for every store that keeps records (decided on 27 Nov 2026).
//
// Records are kept with no expiry until a store reaches its limit; then the
// oldest are deleted first (by their date, in batches) and the newest stay,
// so a new record is always stored. One setting for every service,
// LOG_DISK_LIMIT: a share of the disk ("5%") or a size ("5GB", "500MB").
// Unset is the default (5%); zero, negative or junk is refused at start
// (instrumentation.ts).
//
// How it is measured: the store's data size (MongoDB's collStats.size, the
// uncompressed BSON bytes, which falls when documents are deleted; the
// allocated file size does not) against the limit; a share is a share of the
// disk the database runs on (dbStats.fsTotalSize). Checked after writes, at
// most once per LOG_PRUNE_INTERVAL_SECONDS (default 30) and never awaited by
// the write: a write does not wait for the cap and does not fail because of it.
// Why a pruning step and not a capped collection: convertToCapped needs a new
// collection for the existing data, blocks writes while it copies, forbids
// deleting a document (a withdrawn agreement, an expired share link) and
// cannot say "a share of the disk".

export const DEFAULT_LIMIT = "5%";

export type DiskLimit = { percent: number } | { bytes: number };

const UNITS: Record<string, number> = {
  B: 1,
  KB: 1e3,
  MB: 1e6,
  GB: 1e9,
  TB: 1e12,
  KIB: 2 ** 10,
  MIB: 2 ** 20,
  GIB: 2 ** 30,
  TIB: 2 ** 40,
};

/** LOG_DISK_LIMIT as a limit: unset or empty is the default; zero, negative or junk throws. */
export const parseDiskLimit = (raw: string | undefined): DiskLimit => {
  const text = raw?.trim() || DEFAULT_LIMIT;
  const bad = () =>
    new Error(`LOG_DISK_LIMIT=${JSON.stringify(text)} is not a share like 10% or a size like 5GB (above 0)`);
  if (text.endsWith("%")) {
    const percent = Number(text.slice(0, -1));
    if (!Number.isFinite(percent) || percent <= 0 || percent > 100) throw bad();
    return { percent };
  }
  const match = /^(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB|KIB|MIB|GIB|TIB)?$/i.exec(text);
  if (!match) throw bad();
  const bytes = Math.floor(Number(match[1]) * UNITS[(match[2] ?? "B").toUpperCase()]);
  if (bytes <= 0) throw bad();
  return { bytes };
};

/** The limit in bytes; a share needs the disk's size (undefined when it is not known). */
export const limitBytes = (limit: DiskLimit, diskTotal?: number): number | undefined => {
  if ("bytes" in limit) return limit.bytes;
  return diskTotal ? Math.max(1, Math.floor((diskTotal * limit.percent) / 100)) : undefined;
};

export const limitText = (limit: DiskLimit) =>
  "percent" in limit ? `${limit.percent}%` : `${limit.bytes} bytes`;

/** Every store that keeps records, and the date its oldest records are found by. */
export const STORES = [
  { collection: "requests", field: "date" },
  { collection: "errors", field: "date" },
  { collection: "sessions", field: "date" },
  { collection: "feedback", field: "date" },
  // Messages a user chose to send as "flagged by mistake", one explicit action each.
  { collection: "flag_reports", field: "date" },
  // An undo or a hand edit of a search: a name and a time, no text.
  { collection: "signals", field: "date" },
  // One document per user, the latest answer: the oldest answers go first; a user whose
  // answer went is asked again and, until then, counts as "no" (nothing stored with text).
  { collection: "consents", field: "date" },
  // Counters that expire with their window; capped like the rest.
  { collection: "signin_attempts", field: "resetAt" },
] as const;

export type StoreName = (typeof STORES)[number]["collection"];

const MAX_BATCHES = 200;
const BATCH = 500;

/**
 * Deletes the oldest records until the collection's data size is within the
 * limit; returns how many it deleted. The newest record is never deleted.
 * Records without the date count as the oldest.
 */
export const pruneCollection = async (
  db: Db,
  collection: string,
  field: string,
  maxBytes: number
): Promise<number> => {
  let deleted = 0;
  for (let i = 0; i < MAX_BATCHES; i++) {
    const stats = (await db.command({ collStats: collection })) as { size?: number; count?: number };
    const size = Number(stats.size ?? 0);
    const count = Number(stats.count ?? 0);
    if (size <= maxBytes || count <= 1) break;
    const average = Math.max(1, Math.floor(size / Math.max(count, 1)));
    // enough records to get under the limit, at least one; the newest always stays
    const want = Math.min(BATCH, Math.max(1, Math.ceil((size - maxBytes) / average)), count - 1);
    const ids = await db
      .collection(collection)
      .find({}, { projection: { _id: 1 } })
      .sort({ [field]: 1 })
      .limit(want)
      .toArray();
    // The newest record as it is now (read after the batch): never in the batch, even when a
    // second prune (another instance, or one that outlived the interval) works on stale counts
    // and its batch would reach the end of the store.
    const [newest] = await db
      .collection(collection)
      .find({}, { projection: { _id: 1 } })
      .sort({ [field]: -1 })
      .limit(1)
      .toArray();
    // Ids may be ObjectIds, which === cannot compare; they are equal through .equals().
    const sameId = (a: unknown, b: unknown) =>
      a === b ||
      (!!a && typeof (a as { equals?: unknown }).equals === "function" && (a as { equals: (x: unknown) => boolean }).equals(b));
    const batch = ids.map((d) => d._id).filter((id) => !newest || !sameId(id, newest._id));
    if (!batch.length) break;
    const result = await db.collection(collection).deleteMany({ _id: { $in: batch } });
    deleted += result.deletedCount;
    if (!result.deletedCount) break;
  }
  if (deleted > 0) {
    console.warn(`${collection}: reached the disk limit of ${maxBytes} bytes, deleted the ${deleted} oldest records`);
  }
  return deleted;
};

const lastRun = new Map<string, number>();
const running = new Set<string>();

/** For tests: forget when each store was last checked. */
export const resetDiskLimitForTests = () => {
  lastRun.clear();
  running.clear();
};

const diskTotalOf = async (db: Db): Promise<number | undefined> => {
  const stats = (await db.command({ dbStats: 1 })) as { fsTotalSize?: number };
  // Undefined when the disk size is not reported: a percent limit then cannot be applied.
  return Number(stats.fsTotalSize) || undefined;
};

const intervalMs = (env: Env) => {
  const seconds = Number(env.LOG_PRUNE_INTERVAL_SECONDS);
  return (Number.isFinite(seconds) && seconds >= 0 && env.LOG_PRUNE_INTERVAL_SECONDS?.trim() ? seconds : 30) * 1000;
};

/**
 * Checks one store against the limit and prunes it when it is over. Throttled
 * per store; never throws. Returns the number deleted (0 when it was not due).
 */
export const enforceDiskLimit = async (
  db: Db,
  collection: string,
  field: string,
  env: Env = process.env,
  now: number = Date.now()
): Promise<number> => {
  const last = lastRun.get(collection);
  if (last !== undefined && now - last < intervalMs(env)) return 0;
  if (running.has(collection)) return 0; // one prune per store at a time in this instance
  lastRun.set(collection, now);
  running.add(collection);
  try {
    const maxBytes = limitBytes(parseDiskLimit(env.LOG_DISK_LIMIT), await diskTotalOf(db));
    if (!maxBytes) return 0;
    return await pruneCollection(db, collection, field, maxBytes);
  } catch (e) {
    console.error(`disk limit of ${collection} failed:`, e instanceof Error ? e.message : e);
    return 0;
  } finally {
    running.delete(collection);
  }
};

/**
 * Called after a write. Starts the check and returns at once (a write never
 * waits for the cap); the work goes on in the background.
 */
export const pruneAfterWrite = (
  db: Db,
  collection: StoreName,
  env: Env = process.env
): void => {
  const store = STORES.find((s) => s.collection === collection);
  if (!store) return;
  void enforceDiskLimit(db, store.collection, store.field, env);
};

export type StoreStatus = {
  store: string;
  sizeBytes?: number;
  records?: number;
  limitBytes?: number;
  limit?: string;
  shareUsed?: number;
  diskTotalBytes?: number;
  error?: string;
};

/** Size, limit and share used of every store, read only (the health report, for the monitor). */
export const storeStatuses = async (db: Db, env: Env = process.env): Promise<StoreStatus[]> => {
  let limit: DiskLimit;
  try {
    limit = parseDiskLimit(env.LOG_DISK_LIMIT);
  } catch (e) {
    return [{ store: "*", error: e instanceof Error ? e.message : String(e) }];
  }
  let diskTotal: number | undefined;
  try {
    diskTotal = await diskTotalOf(db);
  } catch {
    diskTotal = undefined;
  }
  const max = limitBytes(limit, diskTotal);
  return Promise.all(
    STORES.map(async ({ collection }): Promise<StoreStatus> => {
      try {
        const stats = (await db.command({ collStats: collection })) as { size?: number; count?: number };
        const size = Number(stats.size ?? 0);
        return {
          store: collection,
          sizeBytes: size,
          records: Number(stats.count ?? 0),
          limitBytes: max,
          limit: limitText(limit),
          shareUsed: max ? Math.round((size / max) * 10_000) / 10_000 : undefined,
          diskTotalBytes: diskTotal,
        };
      } catch (e) {
        // a collection that does not exist yet has nothing stored
        const message = e instanceof Error ? e.message : String(e);
        return /ns not found|not found/i.test(message)
          ? { store: collection, sizeBytes: 0, records: 0, limitBytes: max, limit: limitText(limit), shareUsed: 0 }
          : { store: collection, error: message };
      }
    })
  );
};
