import { SpotQuery } from "@/types/spotQuery";

// One id per request from the browser on: the client sends it, the server
// route records it with any error and passes it to the service, and the
// client's own error record carries it too, so the two records join.

export const REQUEST_ID_HEADER = "X-Request-ID";

const REQUEST_ID = /^[A-Za-z0-9-]{8,64}$/;

export const newRequestId = (): string => {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return uuid;
  // Old browsers and plain-HTTP pages have no randomUUID.
  return Array.from({ length: 32 }, () =>
    Math.floor(Math.random() * 16).toString(16)
  ).join("");
};

/** The request id the client sent, or a new one when it sent none or junk. */
export const requestIdFrom = (headers: Headers): string => {
  const sent = headers.get(REQUEST_ID_HEADER);
  return sent && REQUEST_ID.test(sent) ? sent : newRequestId();
};

/** A request id from an untrusted body, or undefined. */
export const cleanRequestId = (value: unknown): string | undefined =>
  typeof value === "string" && REQUEST_ID.test(value) ? value : undefined;

/**
 * The query and the prompt of a call to /api/queryOSM or /api/validateQuery.
 * The client sends `{ spotQuery, prompt }`; a bare query (older clients) is
 * read as the query alone.
 */
export const queryRequest = (
  data: Record<string, unknown>
): { spotQuery: SpotQuery; prompt?: string } => {
  if (data && typeof data.spotQuery === "object" && data.spotQuery !== null) {
    return {
      spotQuery: data.spotQuery as SpotQuery,
      prompt: typeof data.prompt === "string" ? data.prompt : undefined,
    };
  }
  return { spotQuery: data as unknown as SpotQuery, prompt: undefined };
};
