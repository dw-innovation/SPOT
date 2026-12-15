type Env = Record<string, string | undefined>;

// Fail fast: a call to a service ends after UPSTREAM_TIMEOUT_MS (50 s), so the platform's
// 60 s limit (maxDuration) is never the first to fire and the user gets a named error
// ("timeout") instead of "UnknownError". The services end their own work earlier (the NLP at
// 45 s, the chat turn at 45 s, the query API at TIMEOUT).

export const DEFAULT_UPSTREAM_TIMEOUT_MS = 50_000;
export const DEFAULT_TAG_SEARCH_TIMEOUT_MS = 10_000;

/**
 * One time budget for a route that calls the chat API and then the tag search: the chat call
 * (up to UPSTREAM_TIMEOUT_MS) and every tag lookup after it share it, so together they end before
 * the platform's 60 s limit (maxDuration) whatever each one's own limit is.
 */
export const ROUTE_BUDGET_MS = 55_000;

/** The time left until `deadline` (a Date.now() value), at least 0. */
export const msLeft = (deadline: number, now: number = Date.now()) => Math.max(0, deadline - now);

export const positiveInt = (raw: string | undefined, fallback: number) => {
  const value = Number(raw);
  return Number.isInteger(value) && value > 0 ? value : fallback;
};

export const upstreamTimeoutMs = (env: Env = process.env) =>
  positiveInt(env.UPSTREAM_TIMEOUT_MS, DEFAULT_UPSTREAM_TIMEOUT_MS);

export const tagSearchTimeoutMs = (env: Env = process.env) =>
  positiveInt(env.TAG_SEARCH_TIMEOUT_MS, DEFAULT_TAG_SEARCH_TIMEOUT_MS);

/** A signal that aborts after the upstream timeout. */
export const upstreamSignal = (env: Env = process.env): AbortSignal =>
  AbortSignal.timeout(upstreamTimeoutMs(env));

/** Whether an error is an abort by a timeout signal (or a fetch that was aborted). */
export const isTimeoutError = (error: unknown): boolean =>
  error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");

/** The tag search could not answer (down, slow, not JSON): a 503, not a fault of the model. */
export class TagSearchUnavailableError extends Error {}
