import crypto from "crypto";

import { pruneAfterWrite } from "./diskLimit";
import mongoClientPromise from "./mongoClient";

type Env = Record<string, string | undefined>;

// A limit on sign-in attempts per account: a password or a code request
// for the same account at most SIGN_IN_LIMIT times (default 10) in 15
// minutes, counted in the database so it holds across server instances. The
// account is stored as a hash only. A database that cannot be asked does not
// lock anyone out (the attempt goes on, logged).

export const SIGN_IN_WINDOW_MS = 15 * 60_000;
const DEFAULT_LIMIT = 10;

export const signInLimit = (env: Env = process.env): number | undefined => {
  const raw = env.SIGN_IN_LIMIT?.trim().toLowerCase();
  if (!raw) return DEFAULT_LIMIT;
  if (raw === "off" || raw === "0") return undefined;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 1) {
    console.error(`SIGN_IN_LIMIT=${raw} is not a whole number above 0; ${DEFAULT_LIMIT} is used`);
    return DEFAULT_LIMIT;
  }
  return value;
};

export const accountKey = (kind: string, account: string) =>
  `${kind}:${crypto.createHash("sha256").update(account.trim().toLowerCase()).digest("hex")}`;

type Attempts = { _id: string; count: number; resetAt: Date };

let expiryIndexMade = false;

/** Counts one attempt; true when the account is over its limit (the attempt is refused). */
export const overSignInLimit = async (
  key: string,
  env: Env = process.env,
  now: Date = new Date()
): Promise<boolean> => {
  const limit = signInLimit(env);
  if (limit === undefined) return false;
  try {
    const db = (await mongoClientPromise()).db(env.MONGODB_DBNAME);
    const attempts = db.collection<Attempts>("signin_attempts");
    if (!expiryIndexMade) {
      expiryIndexMade = true;
      // MongoDB removes a counter once its window is over.
      await attempts
        .createIndex({ resetAt: 1 }, { expireAfterSeconds: 0 })
        .catch((e) => console.error("signin_attempts index failed:", e));
    }
    // A window that has run out starts again at 1.
    await attempts.deleteOne({ _id: key, resetAt: { $lte: now } });
    const updated = await attempts.findOneAndUpdate(
      { _id: key },
      {
        $inc: { count: 1 },
        // Only set on the first attempt: later tries do not extend the window.
        $setOnInsert: { resetAt: new Date(now.getTime() + SIGN_IN_WINDOW_MS) },
      },
      { upsert: true, returnDocument: "after" }
    );
    pruneAfterWrite(db, "signin_attempts", env);
    return (updated?.count ?? 0) > limit;
  } catch (e) {
    console.error("overSignInLimit failed:", e instanceof Error ? e.message : e);
    return false;
  }
};
