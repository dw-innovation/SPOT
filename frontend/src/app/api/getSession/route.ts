import { NextRequest, NextResponse } from "next/server";

import { connectToDatabase, sessionExpired } from "@/lib/db";

export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const id = searchParams.get("id");

  // Validate if 'id' query parameter exists
  if (!id) {
    return NextResponse.json(
      { message: "missingSessionId", status: "error" },
      { status: 400 }
    );
  }

  try {
    // Connect to MongoDB and get the 'sessions' collection
    const db = await connectToDatabase();
    const collection = db.collection("sessions");

    // Search for the session by its 'id'
    const result = await collection.findOne({ id: id });

    // An unknown link is a 404 the page can explain, not an empty 200.
    // An expired link is gone too, even before the TTL index has removed it.
    if (!result?.settings?.data || sessionExpired(result.date)) {
      return NextResponse.json(
        { status: "error", errorType: "sessionNotFound", message: "sessionNotFound" },
        { status: 404 }
      );
    }

    return NextResponse.json(
      {
        status: "success",
        message: "sessionFound",
        data: result.settings.data,
      },
      { status: 200 }
    );
  } catch (error: any) {
    // Handle any errors during the database operation
    return NextResponse.json(
      {
        status: "error",
        message: "errorFindingSession",
        error: error.message,
      },
      { status: 500 }
    );
  }
}
