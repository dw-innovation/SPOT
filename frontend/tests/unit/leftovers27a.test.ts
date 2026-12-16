import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/mongoClient", () => ({
  default: async () => ({
    db: () => ({
      collection: () => ({ createIndexes: async () => [], createIndex: async () => "ok", insertOne: async () => ({}), listIndexes: () => ({ toArray: async () => [] }) }),
      command: async () => ({ ok: 1 }),
    }),
  }),
}));

import { checkStartSettings, dropTtlIndex, ensureIndexes, resetIndexesForTests } from "@/lib/db";
import { ROUTE_BUDGET_MS } from "@/lib/upstreamTimeout";

type Index = { name: string; key: Record<string, number>; expireAfterSeconds?: number };

/** A database that keeps its indexes the way MongoDB lists them. */
const fakeDb = (initial: Record<string, Index[]> = {}) => {
  const indexes: Record<string, Index[]> = {};
  for (const name of ["errors", "sessions", "requests"]) indexes[name] = [{ name: "_id_", key: { _id: 1 } }, ...(initial[name] ?? [])];
  const dropped: string[] = [];
  const db = {
    collection: (collection: string) => ({
      createIndexes: async () => [],
      createIndex: async (key: Record<string, number>, options?: { name: string; expireAfterSeconds?: number }) => {
        indexes[collection] = indexes[collection].filter((i) => i.name !== options?.name);
        indexes[collection].push({ name: options?.name ?? "x", key, expireAfterSeconds: options?.expireAfterSeconds });
        return "ok";
      },
      listIndexes: () => ({ toArray: async () => [...indexes[collection]] }),
      dropIndex: async (name: string) => {
        dropped.push(`${collection}.${name}`);
        indexes[collection] = indexes[collection].filter((i) => i.name !== name);
      },
    }),
    command: async () => ({ ok: 1 }),
  };
  return { db: db as never, indexes, dropped };
};

const expiring = (indexes: Record<string, Index[]>) =>
  Object.entries(indexes).flatMap(([c, list]) => list.filter((i) => i.expireAfterSeconds !== undefined).map((i) => `${c}.${i.name}`));

describe("27a point 2: unsetting a retention setting leaves no expiry index", () => {
  beforeEach(() => {
    resetIndexesForTests();
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
  });
  afterEach(() => vi.restoreAllMocks());

  it("sets, then unsets, and finds no expireAfterSeconds left", async () => {
    const { db, indexes, dropped } = fakeDb();
    await ensureIndexes(db, { ERROR_RECORD_TTL_DAYS: "30", REQUEST_LOG_TTL_DAYS: "7", SESSION_TTL_DAYS: "14" });
    expect(expiring(indexes).sort()).toEqual(["errors.date_ttl", "requests.date_ttl", "sessions.date_ttl"]);
    resetIndexesForTests();
    await ensureIndexes(db, { SESSION_TTL_DAYS: "keep" });   // errors and requests unset, sessions "keep"
    expect(expiring(indexes)).toEqual([]);
    expect(dropped.sort()).toEqual(["errors.date_ttl", "requests.date_ttl", "sessions.date_ttl"]);
    expect(console.warn).toHaveBeenCalledTimes(3);
  });

  it("only touches an index of that name that has an expiry, and the plain date indexes stay", async () => {
    const { db, indexes, dropped } = fakeDb({
      errors: [{ name: "date_-1", key: { date: -1 } }, { name: "date_ttl", key: { date: 1 }, expireAfterSeconds: 99 }],
      requests: [{ name: "date_ttl", key: { date: 1 } }],   // a plain index that happens to carry the name
    });
    await ensureIndexes(db, { SESSION_TTL_DAYS: "keep" });
    expect(dropped).toEqual(["errors.date_ttl"]);
    expect(indexes.errors.map((i) => i.name)).toEqual(["_id_", "date_-1"]);
    expect(indexes.requests.map((i) => i.name)).toEqual(["_id_", "date_ttl"]);
  });

  it("a collection that is not there yet, or a failing drop, never stops the start", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const missing = { collection: () => ({ listIndexes: () => ({ toArray: async () => { throw Object.assign(new Error("ns"), { code: 26 }); } }) }) } as never;
    expect(await dropTtlIndex(missing, "errors", "date")).toBe(false);
    expect(console.error).not.toHaveBeenCalled();
    const broken = { collection: () => ({ listIndexes: () => ({ toArray: async () => { throw new Error("down"); } }) }) } as never;
    expect(await dropTtlIndex(broken, "errors", "date")).toBe(false);
    expect(console.error).toHaveBeenCalledTimes(1);
  });
});

describe("27a point 6: junk settings stop the start with their name", () => {
  it("accepts unset, empty and good values", () => {
    expect(() => checkStartSettings({})).not.toThrow();
    expect(() => checkStartSettings({ ERROR_RECORD_TTL_DAYS: " ", SESSION_TTL_DAYS: "keep", UPSTREAM_TIMEOUT_MS: "20000" })).not.toThrow();
    expect(() => checkStartSettings({ REQUEST_LOG_TTL_DAYS: "0.5", TAG_SEARCH_TIMEOUT_MS: "5000", MONGODB_MAX_POOL_SIZE: "20" })).not.toThrow();
  });

  it.each([
    ["ERROR_RECORD_TTL_DAYS", "0"], ["ERROR_RECORD_TTL_DAYS", "-3"], ["REQUEST_LOG_TTL_DAYS", "forever"],
    ["SESSION_TTL_DAYS", "0"], ["SESSION_TTL_DAYS", "week"],
    ["UPSTREAM_TIMEOUT_MS", "0"], ["UPSTREAM_TIMEOUT_MS", "soon"], ["UPSTREAM_TIMEOUT_MS", "1.5"],
    ["TAG_SEARCH_TIMEOUT_MS", "-1"], ["MONGODB_SERVER_SELECTION_TIMEOUT_MS", "x"], ["MONGODB_MAX_POOL_SIZE", "0"],
  ])("refuses %s=%s", (name, value) => {
    expect(() => checkStartSettings({ [name]: value })).toThrow(new RegExp(name));
  });
});

describe("27a point 5: the chat call and the tag lookups share one budget below 60 s", () => {
  // The lookups and the route's budget are in the one API now (api/tests); the constant is still here.
  it("the route's budget is below the platform's 60 s", () => {
    expect(ROUTE_BUDGET_MS).toBeLessThan(60_000);
  });
});
