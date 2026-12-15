import { NextRequest, NextResponse } from "next/server";
import { getServerSession } from "next-auth";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { authOptions } from "@/lib/auth";
import {
  ChatQueryConversionError,
  chatQueryToSpotQuery,
} from "@/lib/chatQuery.server";
import { cleanSearchResult } from "@/lib/chatResult";
import { consentHeaders } from "@/lib/consent";
import { readConsent, requestConsent } from "@/lib/consent.server";
import { createUpstreamRoute } from "@/lib/createUpstreamRoute";
import { persistErrorReport } from "@/lib/errorReporting.server";
import { nlpModel } from "@/lib/nlpModel";
import { readJsonObject } from "@/lib/requestBody";
import { REQUEST_ID_HEADER, requestIdFrom } from "@/lib/requestContext";
import { logRequest, readAnswer, storesText } from "@/lib/requestLog.server";
import { serviceAuthHeaders } from "@/lib/serviceToken.server";
import {
  isTimeoutError,
  msLeft,
  ROUTE_BUDGET_MS,
  TagSearchUnavailableError,
  upstreamTimeoutMs,
} from "@/lib/upstreamTimeout";
import { ChatQuery } from "@/types/chatQuery";

export const maxDuration = 60;

const ROUTE = "/api/transformSentence";

// The NLP and the chat API take at most 2,000 characters; a longer sentence is
// refused here, before a service is asked.
export const MAX_SENTENCE_CHARS = 2_000;

const tooLong = (sentence: unknown) =>
  typeof sentence === "string" && sentence.length > MAX_SENTENCE_CHARS;

/** A two-letter country code for the chat's helplines (lib/helpCard.ts sends it), or undefined. */
export const cleanCountry = (country: unknown): string | undefined =>
  typeof country === "string" && /^[A-Za-z]{2}$/.test(country) ? country.toUpperCase() : undefined;

const transformWithNlpApi = createUpstreamRoute({
  route: ROUTE,
  url: () => `${process.env.NLP_API}/transform-sentence-to-imr`,
  requireUsername: true,
  // `country` is for the chat's helplines only; the NLP does not get it.
  buildBody: ({ country: _country, ...data }, session) => ({
    ...data,
    environment: process.env.ENVIRONMENT || "production",
    username: anonymizeUser(session),
    model: nlpModel(),
  }),
  errorContext: (data) => ({
    prompt: typeof data.sentence === "string" ? data.sentence : undefined,
  }),
  // The user's agreement goes to the NLP, which stores the text only with it.
  withConsent: true,
  logRequestBody: true,
  onDone: async ({ data, session, requestId, response, durationMs, consent }) => {
    const { errorType, query } = await readAnswer(response);
    await logRequest({
      consent: consent?.agreed,
      consentVersion: consent?.version,
      route: ROUTE,
      path: "oneshot",
      requestId,
      userId: anonymizeUser(session),
      status: response.status,
      errorType,
      durationMs,
      prompt: typeof data.sentence === "string" ? data.sentence : "",
      query,
    });
  },
});

const errorResponse = (message: string, status: number, requestId?: string) =>
  NextResponse.json({ status: "error", message, requestId }, { status });

// Sends the sentence to the SPOT Chat API and converts its query into a
// SpotQuery, returned as `imr` like the NLP API does. Follow-up messages send
// the previous `query` and `history` along, so the chat refines the search.
const transformWithChatApi = async (req: NextRequest) => {
  const session = await getServerSession(authOptions);
  if (!session?.user?.name) return errorResponse("unauthenticated", 401);
  const requestId = requestIdFrom(req.headers);

  const body = await readJsonObject(req);
  if (!body.ok) return body.response;
  const { sentence, query = null, history = [] } = body.data;
  if (typeof sentence !== "string" || !sentence.trim()) {
    return errorResponse("emptySentence", 400, requestId);
  }
  if (tooLong(sentence)) return errorResponse("promptTooLong", 400, requestId);
  const country = cleanCountry(body.data.country);
  // What the last search found, for the chat's answers about it: passed on, never logged.
  const searchResult = cleanSearchResult(body.data.searchResult);
  const userId = anonymizeUser(session);
  const consent = requestConsent(await readConsent(userId), req.headers);
  const started = Date.now();
  // One budget for the chat call and the tag lookups after it, below the platform's 60 s.
  const deadline = started + ROUTE_BUDGET_MS;
  // Every answer from here on is one record of the request log.
  const done = async (
    response: NextResponse,
    errorType?: string,
    query?: unknown,
    refusal?: string,
    selfHarmInfo?: { rule?: unknown; matched?: unknown; language?: unknown }
  ): Promise<NextResponse> => {
    // The platform log gets the sentence only from users who agreed, and
    // never for a message declined as self-harm:
    // written once the answer is known.
    if (storesText({ consent: consent.agreed, selfHarm: refusal === "self_harm" })) {
      console.log({ sentence, username: userId });
    }
    await logRequest({
      route: ROUTE,
      path: "chat",
      requestId,
      userId,
      status: response.status,
      errorType,
      durationMs: Date.now() - started,
      prompt: sentence,
      query,
      consent: consent.agreed,
      consentVersion: consent.version,
      refusal,
      selfHarm: refusal === "self_harm",
      selfHarmInfo,
    });
    return response;
  };

  const report = (errorType: string, message: string, status: number) =>
    persistErrorReport({
      errorType,
      severity: "error",
      source: "server",
      route: ROUTE,
      message,
      status,
      prompt: sentence,
      requestId,
      userId,
      consent,
    });

  try {
    const response = await fetch(`${process.env.SPOT_CHAT_API}/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...serviceAuthHeaders(),
        // the older shared key, still sent when set (the chat accepts the token or the key)
        ...(process.env.SPOT_CHAT_API_KEY ? { "X-API-Key": process.env.SPOT_CHAT_API_KEY } : {}),
        [REQUEST_ID_HEADER]: requestId,
        // The chat's rate limit counts per user (the pseudonymous id), not per server.
        ...(userId ? { "X-Spot-User": userId } : {}),
        // The chat API logs no text either way; sent so every service knows.
        ...consentHeaders(consent),
      },
      body: JSON.stringify({
        message: sentence,
        query,
        history,
        // Only for the self-harm reply's helplines; the chat API does not log it.
        ...(country ? { country } : {}),
        ...(searchResult ? { search_result: searchResult } : {}),
      }),
      // the chat API ends a turn at 45 s; this ends the call at 50 s, before the platform's 60 s
      signal: AbortSignal.timeout(Math.min(upstreamTimeoutMs(), msLeft(deadline))),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      const message =
        typeof errorData.detail === "string"
          ? errorData.detail
          : "Unknown error occurred";
      // 401 means our key is wrong, not the user's input.
      if (response.status >= 500 || response.status === 401) {
        await report("upstreamError", message, response.status);
      }
      return done(
        errorResponse(message, response.status === 401 ? 500 : response.status, requestId),
        response.status >= 500 || response.status === 401 ? "upstreamError" : "upstreamRejected"
      );
    }

    const data: {
      reply: string;
      query: ChatQuery;
      refusal?: { category?: string; rule?: unknown; matched?: unknown; language?: unknown } | null;
    } = await response.json();
    // A declined message never becomes a search (RM pkg5): no tag lookups,
    // no conversion, an empty search the client stops at.
    if (data.refusal) {
      const imr = { area: { type: "bbox" }, nodes: [], edges: [] };
      return done(
        NextResponse.json({ ...data, imr, inputSentence: sentence }),
        undefined,
        undefined,
        data.refusal.category ?? "unknown",
        data.refusal
      );
    }
    const imr = await chatQueryToSpotQuery(data.query, deadline);

    return done(NextResponse.json({ ...data, imr, inputSentence: sentence }), undefined, imr);
  } catch (error: unknown) {
    const message =
      error instanceof Error ? error.message : "An unexpected error occurred";
    if (error instanceof ChatQueryConversionError) {
      return done(errorResponse(message, 400, requestId), "chatQueryConversion");
    }
    if (isTimeoutError(error)) {
      await report("upstreamTimeout", "the chat API did not answer in time", 504);
      return done(errorResponse("timeout", 504, requestId), "upstreamTimeout");
    }
    if (error instanceof TagSearchUnavailableError) {
      await report("tagSearchUnavailable", message, 503);
      return done(
        NextResponse.json(
          { status: "error", errorType: "tagSearchUnavailable", message: "tagSearchUnavailable", requestId },
          { status: 503 }
        ),
        "tagSearchUnavailable"
      );
    }
    await report("upstreamUnreachable", message, 500);
    return done(errorResponse(message, 500, requestId), "upstreamUnreachable");
  }
};

// The one-shot path checks the length before the NLP is asked; the request
// body is read again by the upstream route.
const transformOneShot = async (req: NextRequest) => {
  const copy = req.clone();
  const body = await copy.json().catch(() => undefined);
  if (body && tooLong(body.sentence)) {
    return errorResponse("promptTooLong", 400, requestIdFrom(req.headers));
  }
  return transformWithNlpApi(req);
};

export const POST = (req: NextRequest) =>
  process.env.SPOT_CHAT_API
    ? transformWithChatApi(req)
    : transformOneShot(req);
