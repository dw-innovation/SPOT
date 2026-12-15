import { NextRequest, NextResponse } from "next/server";
import { getServerSession } from "next-auth";

import { AreaLookupError, lookupAreas } from "@/lib/areaLookup.server";
import { authOptions } from "@/lib/auth";
import { unauthenticated } from "@/lib/createUpstreamRoute";

// The search areas for a name: Nominatim through the app's server, for
// signed-in users only, cached and paced (lib/areaLookup.server.ts).
export async function GET(req: NextRequest) {
  const session = await getServerSession(authOptions);
  if (!session) return unauthenticated();
  try {
    const body = await lookupAreas(req.nextUrl.searchParams.get("q") ?? "");
    return NextResponse.json(body);
  } catch (e) {
    const status = e instanceof AreaLookupError ? e.status : 502;
    const message = e instanceof AreaLookupError ? e.message : "geocoderFailed";
    return NextResponse.json({ status: "error", errorType: message, message }, { status });
  }
}
