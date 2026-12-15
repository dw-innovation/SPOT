export const maxDuration = 60;

import { NextRequest, NextResponse } from "next/server";
import { getServerSession } from "next-auth";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { authOptions } from "@/lib/auth";
import { readConsent, requestConsent } from "@/lib/consent.server";
import { countClientReports, persistErrorReport } from "@/lib/errorReporting.server";
import { cleanRequestId } from "@/lib/requestContext";
import { ClientErrorPayload } from "@/types/errorReport";

// A report holds a message, a stack, the prompt and the search with its area
// as a box; 16 KB is ample. It was 64 KB, and a whole area outline
// still did not fit.
const MAX_BODY_BYTES = 16 * 1024;
const RATE_LIMIT = { windowMs: 60_000, max: 30 };

// First a cheap limit per server instance, then the same limit counted in the
// database, which holds across instances.
const hits = new Map<string, { count: number; resetAt: number }>();

const isRateLimited = (key: string): boolean => {
  const now = Date.now();
  const entry = hits.get(key);
  if (!entry || entry.resetAt < now) {
    hits.set(key, { count: 1, resetAt: now + RATE_LIMIT.windowMs });
    return false;
  }
  entry.count += 1;
  return entry.count > RATE_LIMIT.max;
};

const answer = (message: string, status: number) =>
  NextResponse.json({ status: "error", message }, { status });

export async function POST(req: NextRequest) {
  // Only a signed-in user writes error records (anyone could write
  // them). A report without a session goes to the platform log only.
  const session = await getServerSession(authOptions);
  const userId = anonymizeUser(session);
  if (!session || !userId) {
    console.warn("trackError without a session, not stored");
    return answer("unauthenticated", 401);
  }

  if (isRateLimited(userId)) return answer("rateLimited", 429);

  const raw = await req.text();
  if (Buffer.byteLength(raw, "utf8") > MAX_BODY_BYTES) return answer("payloadTooLarge", 413);

  let payload: Partial<ClientErrorPayload> & { params?: { errorType?: string; sessionLink?: string } };
  try {
    payload = JSON.parse(raw);
  } catch {
    return answer("invalidJson", 400);
  }
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return answer("invalidJson", 400);
  }

  const recent = await countClientReports(
    userId,
    new Date(Date.now() - RATE_LIMIT.windowMs)
  );
  // Undefined when the database cannot count: then only the isRateLimited check above holds.
  if (recent !== undefined && recent >= RATE_LIMIT.max) return answer("rateLimited", 429);

  // Accept the legacy `{ params: { errorType, sessionLink } }` shape from older clients.
  const legacy = payload.params ?? {};

  const id = await persistErrorReport({
    errorType: String(payload.errorType ?? legacy.errorType ?? "Unknown error occurred").slice(0, 100),
    severity: payload.severity === "info" ? "info" : "error",
    source: "client",
    route: payload.route,
    message: payload.message,
    stack: payload.stack,
    sessionLink: payload.sessionLink ?? legacy.sessionLink,
    prompt: payload.prompt,
    spotQuery: payload.spotQuery,
    requestId: cleanRequestId(payload.requestId),
    userId,
    consent: requestConsent(await readConsent(userId), req.headers),
    userAgent: req.headers.get("user-agent") ?? undefined,
  });

  if (!id) return answer("errorAddingData", 500);

  return NextResponse.json({ status: "success", message: "errorLogged", id });
}
