import type { NextRequest } from "next/server";
import { NextResponse } from "next/server";

import { checkBasicAuth } from "@/lib/basicAuth";

export const middleware = (req: NextRequest) => {
  const verdict = checkBasicAuth(
    req.headers.get("authorization"),
    process.env.HTTP_BASIC_AUTH
  );
  if (verdict === "ok") return NextResponse.next();
  if (verdict === "notConfigured") {
    // Closed, not open, when the password is missing (INF37).
    console.error("HTTP_BASIC_AUTH is not set as user:password: the dashboard stays closed");
    return new NextResponse("The dashboard has no password set", { status: 503 });
  }
  return new NextResponse("Authentication required", {
    status: 401,
    headers: { "WWW-Authenticate": 'Basic realm="SPOT analytics"' },
  });
};
