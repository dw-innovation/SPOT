import { STRINGS } from "@/lib/const/strings/errors";

// Errors of the app's own API routes, with the type the dialogs and the
// error records group by, and the reason the service gave.

type MessageKey = Exclude<keyof typeof STRINGS, `${string}Title`>;

const MESSAGE_KEYS = (Object.keys(STRINGS) as (keyof typeof STRINGS)[]).filter(
  (key): key is MessageKey => !key.endsWith("Title")
);

const isMessageKey = (value: unknown): value is MessageKey =>
  typeof value === "string" && (MESSAGE_KEYS as string[]).includes(value);

/** The services' names for errors the frontend has its own name for. */
const SAME_AS: Record<string, MessageKey> = {
  spot_queryInvalid: "spotQueryInvalid",
  queryTimeout: "timeout",
};

/** Types that keep their name in the records but read like another one. */
const SHOWN_AS: Record<string, MessageKey> = {
  imrInvalid: "spotQueryInvalid",
};

/** Types whose message says it all; the service's wording is not added. */
const COMPLETE: string[] = [
  "noResults",
  "noLocations",
  "timeout",
  "terraIncognita",
  "unauthenticated",
];

export const UNKNOWN_ERROR = "UnknownError";

export class ApiError extends Error {
  /** What the dialogs and the error records go by, e.g. "timeout". */
  readonly errorType: string;
  /** The service's own reason, e.g. a validation message. */
  readonly detail?: string;
  readonly status?: number;
  readonly requestId?: string;

  constructor({
    errorType,
    detail,
    status,
    requestId,
  }: {
    errorType: string;
    detail?: string;
    status?: number;
    requestId?: string;
  }) {
    super(detail || errorType);
    this.name = "ApiError";
    this.errorType = errorType;
    this.detail = detail;
    this.status = status;
    this.requestId = requestId;
  }
}

const field = (body: unknown, name: string): string | undefined => {
  if (!body || typeof body !== "object") return undefined;
  const value = (body as Record<string, unknown>)[name];
  return typeof value === "string" && value ? value : undefined;
};

/**
 * The error type of a failed response: a message that is one of the app's
 * own keys ("areaExceedsLimit", "unauthenticated"), else the service's
 * errorType, else what the status says, else `fallback`.
 */
export const errorTypeOf = (
  status: number,
  body: unknown,
  fallback: string
): string => {
  const message = field(body, "message");
  if (isMessageKey(message)) return message;
  // Only a name: the query API still puts a database error's text there.
  const errorType = field(body, "errorType");
  if (errorType && /^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(errorType)) {
    return SAME_AS[errorType] ?? errorType;
  }
  if (status === 401) return "unauthenticated";
  if (status === 408 || status === 504) return "timeout";
  return fallback;
};

export const apiErrorFrom = (
  status: number,
  body: unknown,
  fallback: string,
  requestId?: string
): ApiError => {
  const errorType = errorTypeOf(status, body, fallback);
  // The NLP and query APIs put the reason in "message", the chat API in "detail". A
  // message that is only the key ("areaExceedsLimit") leaves the reason to "detail": the
  // query API's counts of a large area.
  const message = field(body, "message");
  const reason = message && message !== errorType ? message : field(body, "detail");
  return new ApiError({
    errorType,
    detail: reason && reason !== errorType ? reason : undefined,
    status,
    requestId: field(body, "requestId") ?? requestId,
  });
};

/** The ApiError of a response that is not ok. */
export const readApiError = async (
  response: Response,
  fallback: string,
  requestId?: string
): Promise<ApiError> => {
  const body = await response.json().catch(() => undefined);
  return apiErrorFrom(response.status, body, fallback, requestId);
};

/**
 * Title and Markdown text for an error type. A type the app has no words
 * for gets a general title, never the raw type or message as the title.
 */
export const describeError = (
  errorType: string,
  detail?: string
): { title: string; description: string } => {
  const key = isMessageKey(errorType) ? errorType : SHOWN_AS[errorType];
  const reason =
    detail && detail !== errorType
      ? detail
      : key || errorType === UNKNOWN_ERROR || !errorType
        ? undefined
        : errorType;

  if (key) {
    const description = STRINGS[key];
    return {
      title: STRINGS[`${key}Title`],
      description:
        reason && !COMPLETE.includes(key)
          ? `${description}\n\nDetails: ${reason}`
          : description,
    };
  }
  return {
    title: STRINGS.unknownErrorTitle,
    description: reason
      ? `${STRINGS.unknownError}\n\nDetails: ${reason}`
      : STRINGS.unknownError,
  };
};

/** One line for a place without room for a dialog, e.g. the chat panel. */
export const errorLine = (error: unknown): string => {
  if (!(error instanceof ApiError)) {
    return error instanceof Error && error.message
      ? error.message
      : STRINGS.unknownErrorTitle;
  }
  const { title } = describeError(error.errorType, error.detail);
  return error.detail ? `${title}: ${error.detail}` : title;
};

/** What `setError` takes for any thrown value. */
export const errorReport = (
  error: unknown
): {
  type: string;
  details: { message?: string; stack?: string; requestId?: string };
} => {
  if (error instanceof ApiError) {
    return {
      type: error.errorType,
      details: {
        message: error.detail,
        stack: error.stack,
        requestId: error.requestId,
      },
    };
  }
  if (error instanceof Error) {
    return {
      type: UNKNOWN_ERROR,
      details: { message: error.message, stack: error.stack },
    };
  }
  return { type: UNKNOWN_ERROR, details: { message: String(error) } };
};
