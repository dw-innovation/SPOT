import { NextRequest, NextResponse } from "next/server";
import { getServerSession } from "next-auth";
import shortUUID from "short-uuid";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { authOptions } from "@/lib/auth";
import { connectToDatabase, ensureIndexes } from "@/lib/db";
import { pruneAfterWrite } from "@/lib/diskLimit";
import { readJsonObject } from "@/lib/requestBody";

const MAX_SESSION_BYTES = 1024 * 1024;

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

  // Parse the request payload; a session is the stores' state with the area
  // as a box, far below 1 MB (sessions grew without limit).
  const body = await readJsonObject(req, { maxBytes: MAX_SESSION_BYTES });
  if (!body.ok) return body.response;
  const payload = body.data;

  // Construct the data object to be inserted into the database
  // The owner (the pseudonymous user id) is kept with the session, and
  // the link expires after SESSION_TTL_DAYS (30 by default).
  const data = {
    id: id,
    settings: payload,
    date: new Date(),
    userId: anonymizeUser(session),
  };

  try {
    // Connect to MongoDB and get the 'sessions' collection
    const db = await connectToDatabase();
    await ensureIndexes(db);
    const collection = db.collection("sessions");

    // Insert the new session data into the database
    await collection.insertOne(data);
    pruneAfterWrite(db, "sessions");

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
