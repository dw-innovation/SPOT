import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeMongo } from "./helpers/fakeMongo";

const mongo = vi.hoisted(() => ({ current: undefined as unknown as ReturnType<typeof fakeMongo> }));
vi.mock("@/lib/mongoClient", () => ({ default: async () => mongo.current.client }));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
vi.mock("next-auth", () => ({
  getServerSession: vi.fn(async () => ({ user: { name: "Ann", email: "ann@example.org" } })),
}));

import { writeConsent } from "@/lib/consent.server";
import { resetIndexesForTests } from "@/lib/db";
import {
  enforceDiskLimit,
  limitBytes,
  parseDiskLimit,
  pruneCollection,
  resetDiskLimitForTests,
  STORES,
  storeStatuses,
} from "@/lib/diskLimit";
import { persistErrorReport } from "@/lib/errorReporting.server";
import { logRequest } from "@/lib/requestLog.server";
import { overSignInLimit } from "@/lib/signInLimit.server";

import { POST as saveFeedback } from "../../src/app/api/saveFeedback/route";
import { POST as saveSession } from "../../src/app/api/saveSession/route";

const T0 = Date.parse("2026-01-01T00:00:00Z");
const fill = (docs: Record<string, unknown>[], n: number, field = "date") => {
  for (let i = 0; i < n; i++) docs.push({ n: i, [field]: new Date(T0 + i * 60_000), pad: "x".repeat(200) });
};
const bytes = (docs: Record<string, unknown>[]) => docs.reduce((a, d) => a + JSON.stringify(d).length, 0);

describe("LOG_DISK_LIMIT, read", () => {
  it("reads a share or a size; unset is the default 5%", () => {
    expect(parseDiskLimit(undefined)).toEqual({ percent: 5 });
    expect(parseDiskLimit("")).toEqual({ percent: 5 });
    expect(parseDiskLimit("10%")).toEqual({ percent: 10 });
    expect(parseDiskLimit("5GB")).toEqual({ bytes: 5e9 });
    expect(parseDiskLimit("500 MB")).toEqual({ bytes: 5e8 });
    expect(parseDiskLimit("2gib")).toEqual({ bytes: 2 * 2 ** 30 });
    expect(parseDiskLimit("1048576")).toEqual({ bytes: 1048576 });
  });

  it.each(["0", "0%", "-5%", "101%", "0GB", "junk", "5 parsecs", "%", "ten%"])("refuses %s", (raw) => {
    expect(() => parseDiskLimit(raw)).toThrow(/LOG_DISK_LIMIT/);
  });

  it("a share is of the disk, a size is a size", () => {
    expect(limitBytes({ percent: 10 }, 1000)).toBe(100);
    expect(limitBytes({ percent: 10 }, undefined)).toBeUndefined();
    expect(limitBytes({ bytes: 7 }, 1000)).toBe(7);
  });
});

describe("the oldest go first, the newest stay", () => {
  beforeEach(() => {
    mongo.current = fakeMongo();
    resetDiskLimitForTests();
    resetIndexesForTests();
    vi.stubEnv("LOG_PRUNE_INTERVAL_SECONDS", "0");
  });
  afterEach(() => vi.unstubAllEnvs());

  it.each(STORES.map((s) => [s.collection, s.field]))("%s: the oldest are deleted until the size is under the limit", async (collection, field) => {
    const docs = mongo.current.docs(collection);
    fill(docs, 100, field);
    const limit = Math.floor(bytes(docs) / 2);
    const deleted = await pruneCollection(mongo.current.db as never, collection, field, limit);
    expect(deleted).toBeGreaterThan(0);
    expect(bytes(docs)).toBeLessThanOrEqual(limit);
    const kept = docs.map((d) => d.n as number).sort((a, b) => a - b);
    expect(kept[kept.length - 1]).toBe(99); // the newest stays
    expect(kept).toEqual(kept.map((_, i) => 100 - kept.length + i)); // no gap: only the oldest went
  });

  it("a store under its limit loses nothing; the newest is kept whatever the limit", async () => {
    const docs = mongo.current.docs("requests");
    fill(docs, 5);
    expect(await pruneCollection(mongo.current.db as never, "requests", "date", bytes(docs) * 2)).toBe(0);
    await pruneCollection(mongo.current.db as never, "requests", "date", 1);
    expect(docs.map((d) => d.n)).toEqual([4]);
  });

  it("a prune on stale counts (a second instance, or one that outlived the interval) never deletes the newest", async () => {
    const docs = mongo.current.docs("requests");
    fill(docs, 5);
    const stale = await mongo.current.db.command({ collStats: "requests" }); // read before another prune ran
    docs.splice(0, 3); // that prune deleted the three oldest meanwhile
    const db = { ...mongo.current.db, command: async (cmd: Record<string, unknown>) => (cmd.collStats ? stale : mongo.current.db.command(cmd)) };
    await pruneCollection(db as never, "requests", "date", 1);
    expect(docs.map((d) => d.n)).toEqual([4]); // the newest stays (it went too before)
  });

  it("one prune per store at a time in an instance", async () => {
    const docs = mongo.current.docs("requests");
    fill(docs, 50);
    const env = { LOG_DISK_LIMIT: "1", LOG_PRUNE_INTERVAL_SECONDS: "0" };
    const [a, b] = await Promise.all([
      enforceDiskLimit(mongo.current.db as never, "requests", "date", env, 1),
      enforceDiskLimit(mongo.current.db as never, "requests", "date", env, 2),
    ]);
    expect([a, b].sort()).toEqual([0, 49]);
    expect(docs.map((d) => d.n)).toEqual([49]);
  });

  it("records without the date are the oldest", async () => {
    const docs = mongo.current.docs("errors");
    for (let i = 0; i < 5; i++) docs.push({ old: i, pad: "x".repeat(200) });
    fill(docs, 5);
    await pruneCollection(mongo.current.db as never, "errors", "date", Math.floor(bytes(docs) / 2));
    expect(docs.some((d) => d.old !== undefined)).toBe(false);
    expect(docs.some((d) => d.n === 4)).toBe(true);
  });

  it("the limit as a share of the disk decides (10% of the fake 10 MB disk)", async () => {
    const docs = mongo.current.docs("requests");
    fill(docs, 10);
    expect(await enforceDiskLimit(mongo.current.db as never, "requests", "date", { LOG_DISK_LIMIT: "10%", LOG_PRUNE_INTERVAL_SECONDS: "0" })).toBe(0);
    // a tiny disk share: 0.001% of 10 MB = 100 bytes
    const deleted = await enforceDiskLimit(mongo.current.db as never, "requests", "date", { LOG_DISK_LIMIT: "0.001%", LOG_PRUNE_INTERVAL_SECONDS: "0" }, Date.now() + 1);
    expect(deleted).toBe(9);
  });

  it("checks a store at most once per interval", async () => {
    const env = { LOG_DISK_LIMIT: "100", LOG_PRUNE_INTERVAL_SECONDS: "30" };
    const docs = mongo.current.docs("requests");
    fill(docs, 10);
    const db = mongo.current.db as never;
    expect(await enforceDiskLimit(db, "requests", "date", env, 1_000)).toBeGreaterThan(0);
    fill(docs, 10);
    expect(await enforceDiskLimit(db, "requests", "date", env, 2_000)).toBe(0);
    expect(await enforceDiskLimit(db, "requests", "date", env, 40_000)).toBeGreaterThan(0);
  });

  it("never throws: a database that fails is logged", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const db = { command: async () => { throw new Error("mongo down"); } } as never;
    expect(await enforceDiskLimit(db, "requests", "date", { LOG_DISK_LIMIT: "1" })).toBe(0);
  });

  it("the status lists every store with size, limit and share used", async () => {
    fill(mongo.current.docs("requests"), 10);
    const statuses = await storeStatuses(mongo.current.db as never, { LOG_DISK_LIMIT: "1%" });
    expect(statuses.map((s) => s.store)).toEqual(STORES.map((s) => s.collection));
    const requests = statuses[0];
    expect(requests.limitBytes).toBe(100_000);
    expect(requests.shareUsed).toBeCloseTo((requests.sizeBytes ?? 0) / 100_000, 3);
    expect((await storeStatuses(mongo.current.db as never, { LOG_DISK_LIMIT: "junk" }))[0].error).toMatch(/LOG_DISK_LIMIT/);
  });
});

describe("every write path keeps its store under the limit and stores the new record", () => {
  beforeEach(() => {
    mongo.current = fakeMongo();
    resetDiskLimitForTests();
    resetIndexesForTests();
    vi.stubEnv("LOG_PRUNE_INTERVAL_SECONDS", "0");
    vi.stubEnv("LOG_DISK_LIMIT", "3000");
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  const settle = (collection: string) =>
    vi.waitFor(() => expect(bytes(mongo.current.docs(collection))).toBeLessThanOrEqual(3000 + 600));

  it("requests", async () => {
    fill(mongo.current.docs("requests"), 100);
    await logRequest({ route: "/r", path: "oneshot", requestId: "abcdefgh", status: 200, durationMs: 1, prompt: "newest" }, { REQUEST_LOG: "meta", LOG_DISK_LIMIT: "3000", LOG_PRUNE_INTERVAL_SECONDS: "0" });
    await settle("requests");
    const docs = mongo.current.docs("requests");
    expect(docs.some((d) => d.requestId === "abcdefgh")).toBe(true);
    expect(docs.some((d) => d.n === 0)).toBe(false);
  });

  it("errors", async () => {
    fill(mongo.current.docs("errors"), 100);
    const id = await persistErrorReport({ errorType: "boom", severity: "error", source: "server", route: "/r", consent: { agreed: false } });
    expect(id).toBeTruthy();
    await settle("errors");
    expect(mongo.current.docs("errors").some((d) => d.id === id)).toBe(true);
  });

  it("consents", async () => {
    fill(mongo.current.docs("consents"), 100);
    await writeConsent("user-new", true);
    await settle("consents");
    expect(mongo.current.docs("consents").some((d) => d._id === "user-new")).toBe(true);
  });

  it("signin_attempts", async () => {
    fill(mongo.current.docs("signin_attempts"), 100, "resetAt");
    await overSignInLimit("credentials:new", { SIGN_IN_LIMIT: "5", LOG_DISK_LIMIT: "3000", LOG_PRUNE_INTERVAL_SECONDS: "0" });
    await settle("signin_attempts");
    expect(mongo.current.docs("signin_attempts").some((d) => d._id === "credentials:new")).toBe(true);
  });

  it("sessions and feedback", async () => {
    fill(mongo.current.docs("sessions"), 100);
    const saved = await saveSession(
      new NextRequest("http://spot.example/api/saveSession", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data: {} }),
      })
    );
    const { id } = await saved.json();
    await settle("sessions");
    expect(mongo.current.docs("sessions").some((d) => d.id === id)).toBe(true);

    fill(mongo.current.docs("feedback"), 100);
    const feedback = await saveFeedback(
      new NextRequest("http://spot.example/api/saveFeedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rating: "up" }),
      })
    );
    expect(feedback.status).toBe(200);
    await settle("feedback");
  });
});
