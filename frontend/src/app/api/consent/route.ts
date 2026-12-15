import { NextRequest, NextResponse } from "next/server";
import { getServerSession } from "next-auth";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { authOptions } from "@/lib/auth";
import { CONSENT_VERSION } from "@/lib/consent";
import { answerToShow, readConsent, writeConsent } from "@/lib/consent.server";
import { readJsonObject } from "@/lib/requestBody";

// The user's agreement to store what they type (lib/consent.ts): read it, give
// it, withdraw it. Kept by user id, so it holds across devices.

const answer = (message: string, status: number) =>
  NextResponse.json({ status: "error", errorType: message, message }, { status });

const userOf = async () => anonymizeUser(await getServerSession(authOptions));

export async function GET() {
  const userId = await userOf();
  if (!userId) return answer("unauthenticated", 401);
  const stored = await readConsent(userId);
  const agreed = answerToShow(stored);
  return NextResponse.json({
    agreed,
    version: stored?.version ?? null,
    date: stored?.date ? new Date(stored.date).toISOString() : null,
    // An agreement to an older wording: the page asks again and says why.
    wordingChanged: agreed === null && stored?.agreed === true && stored.version !== CONSENT_VERSION,
  });
}

export async function POST(req: NextRequest) {
  const userId = await userOf();
  if (!userId) return answer("unauthenticated", 401);
  const body = await readJsonObject(req, { maxBytes: 1024 });
  if (!body.ok) return body.response;
  if (typeof body.data.agreed !== "boolean") return answer("badRequest", 400);
  try {
    const stored = await writeConsent(userId, body.data.agreed);
    return NextResponse.json({
      agreed: stored.agreed,
      version: stored.version,
      date: stored.date.toISOString(),
    });
  } catch (e) {
    console.error("writeConsent failed:", e instanceof Error ? e.message : e);
    return answer("consentNotSaved", 503);
  }
}
