import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const connect = vi.fn();
vi.mock("mongodb", () => ({ MongoClient: { connect: (...args: unknown[]) => connect(...args) } }));

const fakeClient = { db: vi.fn((name?: string) => ({ name })) };

describe("one MongoDB client per server instance", () => {
  beforeEach(() => {
    vi.resetModules();
    connect.mockReset();
    delete (globalThis as Record<string, unknown>)._authMongoClient;
    vi.stubEnv("MONGODB_DBNAME", "spot");
    vi.stubEnv("MONGODB_URI", "mongodb://db.example:27017");
  });
  afterEach(() => vi.unstubAllEnvs());

  it("shares the client between the sign-in adapter, the error records and the session routes", async () => {
    connect.mockResolvedValue(fakeClient);
    const { default: mongoClientPromise } = await import("@/lib/mongoClient");
    const { connectToDatabase } = await import("@/lib/db");
    await mongoClientPromise();
    await connectToDatabase();
    await connectToDatabase();
    expect(connect).toHaveBeenCalledTimes(1);
    expect(connect.mock.calls[0][1]).toEqual({ maxPoolSize: 10, serverSelectionTimeoutMS: 5000 });
    expect(await connectToDatabase()).toEqual({ name: "spot" });
  });

  it("tries again after a failed connect instead of keeping the failure", async () => {
    connect.mockRejectedValueOnce(new Error("down")).mockResolvedValue(fakeClient);
    const { connectToDatabase } = await import("@/lib/db");
    await expect(connectToDatabase()).rejects.toThrow("down");
    await expect(connectToDatabase()).resolves.toEqual({ name: "spot" });
    expect(connect).toHaveBeenCalledTimes(2);
  });

  it("reads the pool size from MONGODB_MAX_POOL_SIZE", async () => {
    const { maxPoolSize } = await import("@/lib/mongoClient");
    expect(maxPoolSize({ MONGODB_MAX_POOL_SIZE: "25" })).toBe(25);
    expect(maxPoolSize({ MONGODB_MAX_POOL_SIZE: "zero" })).toBe(10);
    expect(maxPoolSize({})).toBe(10);
  });
});
