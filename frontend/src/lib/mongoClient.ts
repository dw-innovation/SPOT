import { MongoClient } from "mongodb";

import { positiveInt } from "@/lib/upstreamTimeout";

// The one MongoDB client of a server instance: NextAuth's adapter, the
// error records, the feedback and the sessions all share it. Before, three
// modules kept their own client, each with the driver's default pool of 100
// connections. Cached on globalThis so dev hot reloads reuse it too.
const globalForMongo = globalThis as unknown as {
  _authMongoClient?: Promise<MongoClient>;
};

/** Connections per server instance (MONGODB_MAX_POOL_SIZE, default 10). */
export const maxPoolSize = (env: Record<string, string | undefined> = process.env) =>
  positiveInt(env.MONGODB_MAX_POOL_SIZE, 10);

/**
 * How long the driver looks for a server before a call fails (MONGODB_SERVER_SELECTION_TIMEOUT_MS,
 * default 5 s; the driver's own is 30 s, which held every request of a down database for 30 s).
 */
export const serverSelectionTimeoutMs = (env: Record<string, string | undefined> = process.env) =>
  positiveInt(env.MONGODB_SERVER_SELECTION_TIMEOUT_MS, 5_000);

const mongoClientPromise = (): Promise<MongoClient> => {
  globalForMongo._authMongoClient ??= MongoClient.connect(
    process.env.MONGODB_URI || "",
    { maxPoolSize: maxPoolSize(), serverSelectionTimeoutMS: serverSelectionTimeoutMs() }
  ).catch((error) => {
    // A failed connect is not cached: the next request tries again.
    globalForMongo._authMongoClient = undefined;
    throw error;
  });
  return globalForMongo._authMongoClient;
};

export default mongoClientPromise;
