import { NextRequest, NextResponse } from "next/server";
import { getServerSession } from "next-auth";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { authOptions } from "@/lib/auth";
import { connectToDatabase } from "@/lib/db";
import { pruneAfterWrite } from "@/lib/diskLimit";
import { readJsonObject } from "@/lib/requestBody";

// "Flagged by mistake?": a message the chat declined as self-harm is
// never stored as text. When the user presses the button on the help card, that one message is
// sent here and stored in `flag_reports` with the rule that flagged it, so the rule can be fixed.
// An explicit action of the user: no agreement is needed and nothing else is ever sent here.
// The message is read from the request, never from the history or the logs.

// The same limit as a search sentence (the chat takes at most 2,000 characters).
const MAX_MESSAGE_CHARS = 2_000;

/** What a flag report keeps: the message, cut at the prompt limit, and the record's own fields. */
export const flagReportFrom = (body: Record<string, unknown>, userId: string | undefined) => {
  const message = typeof body.message === "string" ? body.message.trim() : "";
  if (!message) return null;
  const word = (value: unknown, max: number) => (typeof value === "string" ? value.slice(0, max) : undefined);
  const matched = Array.isArray(body.matched)
    ? body.matched.filter((w): w is string => typeof w === "string").slice(0, 8).map((w) => w.slice(0, 40))
    : [];
  return {
    date: new Date(),
    userId,
    message: message.slice(0, MAX_MESSAGE_CHARS),
    rule: word(body.rule, 20),
    language: word(body.language, 8),
    matched,
  };
};

export async function POST(req: NextRequest) {
  const session = await getServerSession(authOptions);
  if (!session?.user?.name) {
    return NextResponse.json({ status: "error", message: "unauthenticated" }, { status: 401 });
  }
  const body = await readJsonObject(req);
  if (!body.ok) return body.response;
  const report = flagReportFrom(body.data, anonymizeUser(session));
  if (!report) {
    return NextResponse.json({ status: "error", message: "emptyMessage" }, { status: 400 });
  }
  try {
    const db = await connectToDatabase();
    await db.collection("flag_reports").insertOne(report);
    pruneAfterWrite(db, "flag_reports");
    return NextResponse.json({ status: "success" });
  } catch (error) {
    console.error("reportFlag failed:", error);
    return NextResponse.json({ status: "error", message: "errorAddingData" }, { status: 500 });
  }
}
