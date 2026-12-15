import { NextResponse } from "next/server";
import { Session } from "next-auth";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { persistErrorReport } from "@/lib/errorReporting.server";
import { REQUEST_ID_HEADER } from "@/lib/requestContext";
import { serviceAuthHeaders } from "@/lib/serviceToken.server";
import { isTimeoutError, upstreamSignal } from "@/lib/upstreamTimeout";

type ProxyArgs = {
  route: string;
  url: string;
  body: unknown;
  session: Session | null;
  // Surfaced in the error document to make failures reproducible.
  prompt?: string;
  spotQuery?: unknown;
  /** Joins this route's error record with the client's and the service's logs. */
  requestId?: string;
  /** More headers for the service (the user's agreement, lib/consent.ts). */
  headers?: Record<string, string>;
  /** The user's answer, already read: the error record keeps text only with it. */
  consent?: { agreed: boolean; version?: string };
};

// 4xx answers that are not about the user's input: the NLP's model wrote a
// search that does not fit the IMR schema (422 `imrInvalid`), or this app
// asked for a model the NLP does not have (400 `unknownModel`). Recorded like
// a 5xx, as model and setup faults.
export const RECORDED_CLIENT_ERRORS = new Set(["imrInvalid", "unknownModel"]);

// Forward a JSON POST to a backend service and normalise its errors.
// Upstream 5xx, network failures and the faults above are persisted
// server-side; other 4xx are user-facing and reported by the client via
// setError().
export const proxyUpstream = async ({
  route,
  url,
  body,
  session,
  prompt,
  spotQuery,
  requestId,
  headers,
  consent,
}: ProxyArgs): Promise<NextResponse> => {
  const report = (
    errorType: string,
    message: string,
    status: number,
    stack?: string
  ) =>
    persistErrorReport({
      errorType,
      severity: "error",
      source: "server",
      route,
      message,
      status,
      stack,
      prompt,
      spotQuery,
      requestId,
      userId: anonymizeUser(session),
      consent,
    });

  try {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...serviceAuthHeaders(),
        ...(requestId ? { [REQUEST_ID_HEADER]: requestId } : {}),
        ...headers,
      },
      body: JSON.stringify(body),
      // a service that does not answer ends the call at 50 s, before the platform's 60 s
      signal: upstreamSignal(),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      const message = errorData.message || "Unknown error occurred";
      // The service's own name for the error ("queryTimeout", "imrInvalid"):
      // the client shows and records by it.
      const errorType =
        typeof errorData.errorType === "string" ? errorData.errorType : undefined;

      if (response.status >= 500) {
        await report("upstreamError", message, response.status);
      } else if (errorType && RECORDED_CLIENT_ERRORS.has(errorType)) {
        await report(errorType, message, response.status);
      }

      return NextResponse.json(
        { status: "error", errorType, message, requestId },
        { status: response.status }
      );
    }

    const results = await response.json();
    return NextResponse.json(results, { status: 200 });
  } catch (error: unknown) {
    if (isTimeoutError(error)) {
      await report("upstreamTimeout", "the service did not answer in time", 504);
      return NextResponse.json(
        { status: "error", errorType: "timeout", message: "timeout", requestId },
        { status: 504 }
      );
    }
    const message =
      error instanceof Error ? error.message : "An unexpected error occurred";
    await report(
      "upstreamUnreachable",
      message,
      500,
      error instanceof Error ? error.stack : undefined
    );

    return NextResponse.json(
      { status: "error", errorType: "upstreamUnreachable", message, requestId },
      { status: 500 }
    );
  }
};
