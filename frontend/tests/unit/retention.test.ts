import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/mongoClient", () => ({ default: async () => ({ db: () => ({}) }) }));

import { ensureIndexes, ensureTtlIndex, resetIndexesForTests, ttlDays } from "@/lib/db";

type Call = { collection: string; key: unknown; options?: Record<string, unknown> };

const fakeDb = (conflict = false) => {
  const created: Call[] = [];
  const commands: Record<string, unknown>[] = [];
  const db = {
    collection: (collection: string) => ({
      createIndexes: async () => [],
      createIndex: async (key: unknown, options?: Record<string, unknown>) => {
        if (conflict) throw Object.assign(new Error("IndexOptionsConflict"), { code: 85 });
        created.push({ collection, key, options });
        return "ok";
      },
    }),
    command: async (command: Record<string, unknown>) => {
      commands.push(command);
      return { ok: 1 };
    },
  };
  return { db: db as never, created, commands };
};

describe("error records are kept for ERROR_RECORD_TTL_DAYS when it is set", () => {
  beforeEach(() => resetIndexesForTests());
  afterEach(() => vi.restoreAllMocks());

  it("reads days above 0 and refuses 0, negatives and junk (the start stops, 27a)", () => {
    expect(ttlDays("X", {})).toBeUndefined();
    expect(ttlDays("X", { X: " " })).toBeUndefined();
    expect(ttlDays("X", { X: "90" })).toBe(90);
    expect(ttlDays("X", { X: "0.5" })).toBe(0.5);
    expect(() => ttlDays("X", { X: "0" })).toThrow(/X=0/);
    expect(() => ttlDays("X", { X: "-3" })).toThrow(/X=-3/);
    expect(() => ttlDays("X", { X: "ninety" })).toThrow(/X=ninety/);
  });

  it("makes a TTL index on errors.date when set", async () => {
    const { db, created } = fakeDb();
    await ensureIndexes(db, { ERROR_RECORD_TTL_DAYS: "30", SESSION_TTL_DAYS: "keep" });
    expect(created).toEqual([
      {
        collection: "errors",
        key: { date: 1 },
        options: { name: "date_ttl", expireAfterSeconds: 30 * 86_400 },
      },
    ]);
  });

  it("keeps records as before when unset; share links expire after 30 days", async () => {
    const { db, created } = fakeDb();
    await ensureIndexes(db, {});
    expect(created).toEqual([
      {
        collection: "sessions",
        key: { date: 1 },
        options: { name: "date_ttl", expireAfterSeconds: 30 * 86_400 },
      },
    ]);
  });

  it("never makes an expiry of 0 seconds from a tiny number of days", async () => {
    const { db, created } = fakeDb();
    await ensureTtlIndex(db, "errors", "date", 0.000001);
    expect(created[0]).toMatchObject({ options: { expireAfterSeconds: 1 } });
  });

  it("applies a changed number of days with collMod", async () => {
    const { db, commands } = fakeDb(true);
    await ensureTtlIndex(db, "errors", "date", 7);
    expect(commands).toEqual([
      { collMod: "errors", index: { name: "date_ttl", expireAfterSeconds: 7 * 86_400 } },
    ]);
  });
});
