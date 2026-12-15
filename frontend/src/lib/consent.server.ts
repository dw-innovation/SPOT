import { connectToDatabase } from "@/lib/db";
import { pruneAfterWrite } from "@/lib/diskLimit";

import { CONSENT_HEADER, CONSENT_VERSION } from "./consent";

type Env = Record<string, string | undefined>;

// The stored answers (`consents`): one document per user id, the latest
// answer with its time and the wording's version, and the earlier answers
// (the last 50) so a record's consent can be traced back.
export type StoredConsent = {
  _id: string;
  agreed: boolean;
  version: string;
  date: Date;
  history?: { agreed: boolean; version: string; date: Date }[];
};

/** How long a request waits for the stored answer before it counts as "no" (ms). */
export const CONSENT_WAIT_MS = 1_000;

const withTimeout = <T>(work: Promise<T>, ms: number, fallback: T): Promise<T> =>
  Promise.race([
    work,
    new Promise<T>((resolve) => {
      const timer = setTimeout(() => resolve(fallback), ms);
      timer.unref?.();
    }),
  ]);

const collection = async () =>
  (await connectToDatabase()).collection<StoredConsent>("consents");

/**
 * The user's answer, or undefined when they have not answered or it cannot be
 * read (the database is down, slow or the user is unknown). Undefined counts
 * as "no": without a stored agreement nothing is stored with text.
 */
export const readConsent = async (
  userId: string | undefined
): Promise<StoredConsent | undefined> => {
  if (!userId) return undefined;
  const work = (async () => {
    try {
      const doc = await (await collection()).findOne({ _id: userId });
      return doc ?? undefined;
    } catch (e) {
      console.error("readConsent failed:", e instanceof Error ? e.message : e);
      return undefined;
    }
  })();
  return withTimeout(work, CONSENT_WAIT_MS, undefined);
};

/**
 * Whether the user agreed to the current wording. An agreement to an older
 * version (CONSENT_VERSION changed with the wording) no longer counts: the
 * user is asked again, and until then nothing is stored with text.
 */
export const hasAgreed = (consent: StoredConsent | undefined): boolean =>
  consent?.agreed === true && consent.version === CONSENT_VERSION;

type HeaderSource = { get(name: string): string | null } | null | undefined;

/**
 * The answer a request is handled with: the stored agreement to the current
 * wording, unless the browser sends "no" (the user has just withdrawn and the
 * withdrawal is still being saved, or the page shows "off"). The browser's
 * "yes" is never trusted; without the header the stored answer decides.
 */
export const requestConsent = (
  stored: StoredConsent | undefined,
  headers?: HeaderSource
): { agreed: boolean; version?: string } => {
  const saysNo = headers?.get(CONSENT_HEADER)?.trim().toLowerCase() === "no";
  return { agreed: hasAgreed(stored) && !saysNo, version: stored?.version };
};

/**
 * The stored answer as the page sees it: an agreement to an older wording is
 * no answer, so the question comes again; a refusal holds (nothing is stored
 * with text either way).
 */
export const answerToShow = (stored: StoredConsent | undefined): boolean | null => {
  if (!stored) return null;
  if (stored.agreed === true && stored.version !== CONSENT_VERSION) return null;
  return stored.agreed;
};

/** Stores an answer (given or withdrawn); throws when the database fails. */
export const writeConsent = async (
  userId: string,
  agreed: boolean,
  now: Date = new Date()
): Promise<StoredConsent> => {
  const entry = { agreed, version: CONSENT_VERSION, date: now };
  const db = await connectToDatabase();
  await db.collection<StoredConsent>("consents").updateOne(
    { _id: userId },
    {
      $set: entry,
      $push: { history: { $each: [entry], $slice: -50 } },
    },
    { upsert: true }
  );
  pruneAfterWrite(db, "consents");
  return { _id: userId, ...entry };
};
