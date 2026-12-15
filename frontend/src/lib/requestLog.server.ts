import { connectToDatabase, ensureIndexes } from "@/lib/db";
import { pruneAfterWrite } from "@/lib/diskLimit";
import { compactSpotQuery } from "@/lib/errorRecord";

type Env = Record<string, string | undefined>;

// One record per sentence the app turns into a search, on either path.
// Before, the only trace of a chat-path prompt was a console line in
// the platform log, kept a short time; the one-shot path is logged by the NLP
// API (`nlpRequests`), the chat API logs counts only. So a day without
// prompts, or a path that stopped logging, could not be seen.
//
// REQUEST_LOG:
// - "consent" (default): the text (the prompt, cut at 2,000 characters, and
//   the search, its area as a box) for users who agreed to it being stored,
//   no text for the others (lib/consent.ts).
// - "meta": never any text: time, path, status, error type, duration,
//   request id, the pseudonymous user id and the prompt's length.
// - "full": the text for everyone, agreed or not: for the local stack only.
// - "off": nothing is written.
// Every record says whether the user agreed (`consent`, `consentVersion`).
// The text of a message declined as self-harm is never stored, whatever the mode and the agreement
// (decided on 29 Nov 2026; the setting LOG_SELF_HARM_TEXT is gone). Such a message leaves a
// minimal record instead (`selfHarmRecord`).
export type RequestLogMode = "off" | "meta" | "consent" | "full";

export const requestLogMode = (env: Env = process.env): RequestLogMode => {
  const value = env.REQUEST_LOG?.trim().toLowerCase();
  return value === "off" || value === "full" || value === "meta" ? value : "consent";
};

/** Whether a record may hold what the user typed. */
export const storesText = (
  { consent, selfHarm = false }: { consent?: boolean; selfHarm?: boolean },
  env: Env = process.env
): boolean => {
  const mode = requestLogMode(env);
  if (mode === "off" || mode === "meta") return false;
  if (selfHarm) return false;
  return mode === "full" || consent === true;
};

const MAX_PROMPT_CHARS = 2_000;

export type RequestLogEntry = {
  route: string;
  /** "oneshot" = the NLP API, "chat" = the chat API. */
  path: "oneshot" | "chat";
  requestId: string;
  userId?: string;
  status: number;
  errorType?: string;
  durationMs: number;
  prompt: string;
  /** The search the answer holds (stored only with the text). */
  query?: unknown;
  /** Whether the user agreed that what they type is stored. */
  consent?: boolean;
  /** The wording's version the user answered (lib/consent.ts). */
  consentVersion?: string;
  /** The chat declined the message: its refusal category. */
  refusal?: string;
  /** The message was declined as self-harm (the chat's refusal). */
  selfHarm?: boolean;
  /** What the chat API says about a self-harm refusal, for the minimal record (never the text). */
  selfHarmInfo?: { rule?: unknown; matched?: unknown; language?: unknown };
};

/**
 * The minimal record of a message declined as self-harm (decided on 29 Nov 2026): that it was
 * flagged (the record's `refusal`), which rule fired, the trigger words it matched, its language
 * and its length. The text itself is never stored. The trigger words are pieces of what the user
 * typed, so they are kept only with the agreement; the rest holds no text.
 */
export const selfHarmRecord = (
  entry: Pick<RequestLogEntry, "prompt" | "consent" | "selfHarmInfo">
): Record<string, unknown> => {
  const info = entry.selfHarmInfo ?? {};
  const word = (value: unknown, max: number) =>
    typeof value === "string" ? value.slice(0, max) : undefined;
  const matched = Array.isArray(info.matched)
    ? info.matched.filter((w): w is string => typeof w === "string").slice(0, 8).map((w) => w.slice(0, 40))
    : [];
  return {
    rule: word(info.rule, 20),
    language: word(info.language, 8),
    length: entry.prompt.length,
    ...(entry.consent === true ? { matched } : {}),
  };
};

/**
 * How long an answer waits for its record to be written (ms). The write goes on in
 * the background after that: a normal write takes a few ms and is done when the
 * answer goes out, a database that is down costs a quarter of a second (it was 1 s).
 */
export const LOG_WAIT_MS = 250;

/** Writes the record into `requests`. Never throws, and never holds up the answer for long. */
export const logRequest = async (
  entry: RequestLogEntry,
  env: Env = process.env
): Promise<void> => {
  const mode = requestLogMode(env);
  if (mode === "off") return;
  const doc: Record<string, unknown> = {
    date: new Date(),
    route: entry.route,
    path: entry.path,
    requestId: entry.requestId,
    userId: entry.userId,
    status: entry.status,
    ok: entry.status < 400,
    errorType: entry.errorType,
    durationMs: Math.round(entry.durationMs),
    promptChars: entry.prompt.length,
    commit: env.VERCEL_GIT_COMMIT_SHA?.slice(0, 7),
    consent: entry.consent === true,
    consentVersion: entry.consentVersion,
    refusal: entry.refusal,
  };
  if (entry.selfHarm) doc.selfHarmRecord = selfHarmRecord(entry);
  if (storesText(entry, env)) {
    doc.prompt =
      entry.prompt.length > MAX_PROMPT_CHARS
        ? `${entry.prompt.slice(0, MAX_PROMPT_CHARS)}…`
        : entry.prompt;
    if (entry.query !== undefined) doc.query = compactSpotQuery(entry.query);
  }
  const write = (async () => {
    try {
      const db = await connectToDatabase();
      await ensureIndexes(db);
      await db.collection("requests").insertOne(doc);
      // the disk limit: checked after a write, never waited for
      pruneAfterWrite(db, "requests", env);
    } catch (e) {
      console.error("logRequest failed:", e);
    }
  })();
  // A database that does not answer (down: the driver waits 30 s to pick a
  // server) must not hold up the answer; the write goes on after the wait.
  await Promise.race([
    write,
    new Promise<void>((resolve) => {
      const timer = setTimeout(resolve, LOG_WAIT_MS);
      timer.unref?.();
    }),
  ]);
};

/** The errorType of an error answer, and the search of a good one, read from a copy. */
export const readAnswer = async (
  response: Response
): Promise<{ errorType?: string; query?: unknown }> => {
  const body = await response
    .clone()
    .json()
    .catch(() => undefined);
  if (!body || typeof body !== "object") return {};
  const { errorType, imr } = body as { errorType?: unknown; imr?: unknown };
  return response.ok
    ? { query: imr }
    : { errorType: typeof errorType === "string" ? errorType : undefined };
};
