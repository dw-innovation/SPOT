import { describe, expect, it } from "vitest";

import { buildDemoData, COLLECTIONS, generate, remove, status } from "../demo/demoData.mjs";

type Doc = Record<string, unknown>;

/** A tiny in-memory stand-in for the parts of a MongoDB database the generator uses. */
const fakeDb = (initial: Record<string, Doc[]> = {}) => {
  const store: Record<string, Doc[]> = {};
  for (const name of COLLECTIONS) store[name] = [...(initial[name] ?? [])];
  const matches = (doc: Doc, filter: Doc) =>
    Object.entries(filter).every(([key, cond]) =>
      cond && typeof cond === "object" ? (cond as Doc).$ne !== undefined && doc[key] !== (cond as Doc).$ne : doc[key] === cond
    );
  return {
    store,
    collection: (name: string) => ({
      countDocuments: async (filter: Doc) => store[name].filter((d) => matches(d, filter)).length,
      insertMany: async (docs: Doc[]) => void store[name].push(...docs),
      deleteMany: async (filter: Doc) => {
        const before = store[name].length;
        store[name] = store[name].filter((d) => !matches(d, filter));
        return { deletedCount: before - store[name].length };
      },
    }),
  };
};

const NOW = new Date("2026-11-29T12:00:00Z");

describe("the demo data generator", () => {
  it("marks every record as demo data and gives thumbs, comments, errors, searches and agreements", () => {
    const data = buildDemoData({ now: NOW, days: 14, seed: 3 }) as unknown as Record<string, Doc[]>;
    for (const name of COLLECTIONS) {
      expect(data[name].length).toBeGreaterThan(0);
      for (const doc of data[name]) expect(doc.demo).toBe(true);
    }
    const consents = data.requests.map((r: Doc) => r.consent);
    expect(consents).toContain(true);
    expect(consents).toContain(false);
    expect(data.feedback.some((f: any) => typeof f.feedback.data.feedback === "boolean")).toBe(true);
    expect(data.feedback.some((f: any) => typeof f.feedback.data.text === "string")).toBe(true);
    expect(JSON.stringify(data.nlpRequests[0])).toContain("DEMO DATA");
  });

  it("is the same for the same seed and never reaches past now", () => {
    const a = buildDemoData({ now: NOW, days: 5, seed: 7 });
    const b = buildDemoData({ now: NOW, days: 5, seed: 7 });
    expect(JSON.stringify(a)).toBe(JSON.stringify(b));
    for (const r of a.requests) expect((r as Doc).date as Date).toBeInstanceOf(Date);
    for (const r of a.requests) expect(((r as Doc).date as Date) <= NOW).toBe(true);
  });

  it("removes exactly the demo records and leaves real ones untouched", async () => {
    const real = { nlpRequests: [{ timestamp: "2026-11-01 10:00:00", username: "someone" }], feedback: [{ id: "r1" }] };
    const db = fakeDb(real);
    await generate(db, { now: NOW, days: 3, force: true });
    const removed = (await remove(db)) as Record<string, number>;
    expect(Object.values(removed).reduce((a, b) => a + b, 0)).toBeGreaterThan(0);
    expect(db.store.nlpRequests).toEqual(real.nlpRequests);
    expect(db.store.feedback).toEqual(real.feedback);
    expect(((await status(db)) as Record<string, unknown>).nlpRequests).toEqual({ demo: 0, other: 1 });
  });

  it("refuses a database that holds real records unless told", async () => {
    const db = fakeDb({ errors: [{ id: "real-error" }] });
    await expect(generate(db, { now: NOW, days: 2 })).rejects.toThrow(/not demo data/);
    expect(db.store.nlpRequests).toHaveLength(0);
    await expect(generate(db, { now: NOW, days: 2, force: true })).resolves.toBeTruthy();
    expect(db.store.errors.some((d) => d.id === "real-error")).toBe(true);
  });

  it("replaces earlier demo records instead of doubling them", async () => {
    const db = fakeDb();
    const first = (await generate(db, { now: NOW, days: 4, seed: 2 })) as Record<string, number>;
    await generate(db, { now: NOW, days: 4, seed: 2 });
    expect(db.store.nlpRequests).toHaveLength(first.nlpRequests);
  });
});
