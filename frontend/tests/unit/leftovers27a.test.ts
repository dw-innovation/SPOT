import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/mongoClient", () => ({
  default: async () => ({
    db: () => ({
      collection: () => ({ createIndexes: async () => [], createIndex: async () => "ok", insertOne: async () => ({}), listIndexes: () => ({ toArray: async () => [] }) }),
      command: async () => ({ ok: 1 }),
    }),
  }),
}));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
vi.mock("next-auth", () => ({
  getServerSession: vi.fn(async () => ({ user: { name: "Ann", email: "ann@example.org" } })),
}));
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn(async () => "session-token") }));

import { chatQueryToSpotQuery } from "@/lib/chatQuery.server";
import { checkStartSettings, dropTtlIndex, ensureIndexes, resetIndexesForTests } from "@/lib/db";
import { ROUTE_BUDGET_MS } from "@/lib/upstreamTimeout";

import { POST as transform } from "../../src/app/api/transformSentence/route";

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
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  const query = {
    area: { type: "area", value: "Bonn" },
    entities: [{ id: 0, name: "cafe", type: "nwr" }],
    relations: [],
  } as never;
  const tags = [{ imr: [{ or: [{ key: "amenity", operator: "=", value: "cafe" }] }] }];

  it("a lookup waits at most what is left of the budget, and none once it has run out", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(tags)));
    vi.stubGlobal("fetch", fetchMock);
    const timeouts: number[] = [];
    const real = AbortSignal.timeout.bind(AbortSignal);
    vi.spyOn(AbortSignal, "timeout").mockImplementation((ms: number) => (timeouts.push(ms), real(ms)));
    await chatQueryToSpotQuery(query, Date.now() + 3_000);
    expect(timeouts).toHaveLength(1);
    expect(timeouts[0]).toBeGreaterThan(0);
    expect(timeouts[0]).toBeLessThanOrEqual(3_000);       // not the tag search's own 10 s
    await expect(chatQueryToSpotQuery(query, Date.now() - 1)).rejects.toThrow(/ran out/);
    expect(fetchMock).toHaveBeenCalledTimes(1);           // nothing was asked once the time was gone
    timeouts.length = 0;
    await chatQueryToSpotQuery(query);                    // without a deadline: its own 10 s, as before
    expect(timeouts).toEqual([10_000]);
  });

  it("the route gives the tag lookups only what the chat call left of the 55 s", async () => {
    expect(ROUTE_BUDGET_MS).toBeLessThan(60_000);
    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-28T10:00:00Z"));
    const timeouts: number[] = [];
    const real = AbortSignal.timeout.bind(AbortSignal);
    vi.spyOn(AbortSignal, "timeout").mockImplementation((ms: number) => (timeouts.push(ms), real(ms)));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (String(url).startsWith("http://chat.example")) {
          vi.setSystemTime(new Date("2026-11-28T10:00:49Z"));      // the chat call took 49 s
          return new Response(JSON.stringify({ reply: "ok", query, refusal: null }));
        }
        return new Response(JSON.stringify(tags));
      })
    );
    const answer = await transform(
      new NextRequest("http://spot.example/api/transformSentence", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Request-ID": "req-12345678" },
        body: JSON.stringify({ sentence: "cafes in Bonn" }),
      })
    );
    expect(answer.status).toBe(200);
    expect(timeouts[0]).toBe(50_000);                  // the chat call: its own limit, under what the budget has
    expect(timeouts[1]).toBe(6_000);                   // 55 - 49: the lookup, not its own 10 s (49 + 10 would pass 59)
    expect(timeouts[0] + 0).toBeLessThan(60_000);
  });
});
