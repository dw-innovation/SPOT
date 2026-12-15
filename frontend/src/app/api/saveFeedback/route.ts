import { NextRequest, NextResponse } from "next/server";
import { getServerSession } from "next-auth";
import shortUUID from "short-uuid";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { authOptions } from "@/lib/auth";
import { readConsent, requestConsent } from "@/lib/consent.server";
import { connectToDatabase } from "@/lib/db";
import { pruneAfterWrite } from "@/lib/diskLimit";
import { cleanReasons } from "@/lib/interface36";
import { readJsonObject } from "@/lib/requestBody";

const feedbackWithoutText = (payload: Record<string, unknown>) => {
  const inner = payload.data;
  if (!inner || typeof inner !== "object" || Array.isArray(inner)) return {};
  const { feedback, feedbackId, reasons } = inner as Record<string, unknown>;
  const reasonIds = cleanReasons(reasons);
  return {
    data: {
      ...(typeof feedback === "boolean" ? { feedback } : {}),
      ...(typeof feedbackId === "string" ? { feedbackId } : {}),
      ...(reasonIds.length ? { reasons: reasonIds } : {}),
    },
  };
};

/**
 * What the record keeps. The reasons of a thumbs-down are a choice from a fixed list, never
 * text, so they are kept with or without the agreement; anything else not on the list is dropped.
 */
export const feedbackRecord = (payload: Record<string, unknown>, agreed: boolean) => {
  if (!agreed) return feedbackWithoutText(payload);
  const inner = payload.data;
  if (!inner || typeof inner !== "object" || Array.isArray(inner)) return payload;
  const { reasons, ...rest } = inner as Record<string, unknown>;
  const reasonIds = cleanReasons(reasons);
  return { ...payload, data: { ...rest, ...(reasonIds.length ? { reasons: reasonIds } : {}) } };
};

export async function POST(req: NextRequest) {
  const session = await getServerSession(authOptions);

  if (!session) {
    return NextResponse.json(
      {
        status: "error",
        message: "unauthenticated",
      },
      {
        status: 401,
      }
    );
  }

  // Generate a short UUID for the new session
  const id = shortUUID.generate();

  // Parse the request payload
  const body = await readJsonObject(req);
  if (!body.ok) return body.response;
  const payload = body.data;

  // The thumbs are always kept. The share link (the sentence and the search)
  // and the comment are what the user typed: kept only with the agreement
  // and the record says which, as the request records do.
  const consent = requestConsent(await readConsent(anonymizeUser(session)), req.headers);
  const data = {
    id: id,
    feedback: feedbackRecord(payload, consent.agreed),
    consent: consent.agreed,
    consentVersion: consent.version,
    date: new Date(),
  };

  try {
    // Connect to MongoDB and get the 'feedback' collection
    const db = await connectToDatabase();
    const collection = db.collection("feedback");

    // Insert the new session data into the database
    await collection.insertOne(data);
    pruneAfterWrite(db, "feedback");

    // Return a success response along with the generated ID
    return NextResponse.json(
      {
        status: "success",
        message: "sessionSuccessfullySaved",
        id: id,
      },
      { status: 200 }
    );
  } catch (error: any) {
    // Handle any errors during the database operation
    return NextResponse.json(
      {
        status: "error",
        message: "errorAddingData",
        error: error.message,
      },
      { status: 500 }
    );
  }
}
