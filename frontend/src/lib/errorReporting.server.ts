import shortUUID from "short-uuid";

import { readConsent, requestConsent } from "@/lib/consent.server";
import { connectToDatabase, ensureIndexes } from "@/lib/db";
import { pruneAfterWrite } from "@/lib/diskLimit";
import { compactSpotQuery } from "@/lib/errorRecord";
import { storesText } from "@/lib/requestLog.server";
import { ErrorReport } from "@/types/errorReport";

const MAX_STRING = 8_000;

const clip = (value: unknown): string | undefined => {
  if (value === undefined || value === null) return undefined;
  const str = typeof value === "string" ? value : String(value);
  return str.length > MAX_STRING ? `${str.slice(0, MAX_STRING)}…` : str;
};

type ReportInput = Omit<ErrorReport, "id" | "date" | "commit" | "consent" | "consentVersion"> & {
  /** The user's answer when the caller has read it already; else it is read here. */
  consent?: { agreed: boolean; version?: string };
};

// Persist one error document into the `errors` collection.
// Never throws — error reporting must not break the request that triggered it.
// The prompt and the search are kept only for users who agreed that what
// they type is stored (lib/consent.ts); the record says which.
export const persistErrorReport = async (
  report: ReportInput
): Promise<string | undefined> => {
  const id = shortUUID.generate();
  const errorType = report.errorType || "Unknown error occurred";
  const consent =
    report.consent ??
    (await readConsent(report.userId).then((c) => (c ? requestConsent(c) : undefined)));
  const agreed = consent?.agreed === true;
  // REQUEST_LOG decides as for the request records ("full" keeps the text
  // for everyone on the local stack, "meta" for nobody).
  const withText = storesText({ consent: agreed });

  const doc: ErrorReport & { error: { params: { errorType: string; sessionLink?: string } } } = {
    id,
    date: new Date(),
    errorType,
    severity: report.severity ?? "error",
    source: report.source,
    route: report.route,
    // An upstream message can quote what the user typed (a name in a schema problem, the
    // model's output in a parse error), and a stack starts with the message: both only
    // with the agreement, as the prompt.
    message: withText ? clip(report.message) : undefined,
    stack: withText ? clip(report.stack) : undefined,
    status: report.status,
    sessionLink: report.sessionLink,
    userId: report.userId,
    prompt: withText ? clip(report.prompt) : undefined,
    // The outline as a box and a hash, never whole.
    spotQuery: withText ? compactSpotQuery(report.spotQuery) : undefined,
    consent: agreed,
    consentVersion: agreed ? consent?.version : undefined,
    userAgent: clip(report.userAgent),
    requestId: report.requestId,
    commit: process.env.VERCEL_GIT_COMMIT_SHA?.slice(0, 7),
    // Legacy shape, still read by the analytics dashboard's errorsOverTime action.
    error: { params: { errorType, sessionLink: report.sessionLink } },
  };

  try {
    const db = await connectToDatabase();
    await ensureIndexes(db);
    await db.collection("errors").insertOne(doc);
    pruneAfterWrite(db, "errors");
    return id;
  } catch (e) {
    console.error("persistErrorReport failed:", e, doc);
    return undefined;
  }
};

/**
 * How many error records a user's browser wrote since `since`: the
 * limit of /api/trackError counted in the database, so it holds across server
 * instances. Undefined when the database cannot be asked.
 */
export const countClientReports = async (
  userId: string,
  since: Date
): Promise<number | undefined> => {
  try {
    const db = await connectToDatabase();
    await ensureIndexes(db);
    return await db
      .collection("errors")
      .countDocuments({ userId, source: "client", date: { $gte: since } });
  } catch (e) {
    console.error("countClientReports failed:", e);
    return undefined;
  }
};
