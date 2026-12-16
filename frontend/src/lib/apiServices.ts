import { readApiError, UNKNOWN_ERROR } from "@/lib/apiErrors";
import { ChatSearchResult } from "@/lib/chatResult";
import { CONSENT_HEADER } from "@/lib/consent";
import { areaCandidates } from "@/lib/geocoding";
import { browserCountry } from "@/lib/helpCard";
import { ImageObject } from "@/lib/imageObjects";
import { takePendingPhoto } from "@/lib/pendingPhoto";
import { newRequestId, REQUEST_ID_HEADER } from "@/lib/requestContext";
import useConsentStore from "@/stores/useConsentStore";
import { ChatMessage, ChatQuery, ChatRefusal, ChatTurnResponse } from "@/types/chatQuery";
import { ClientErrorPayload } from "@/types/errorReport";
import { MapTilerFeature } from "@/types/maptiler";
import { NominatimArea, NominatimPlace } from "@/types/nominatim";
import { SpotQuery } from "@/types/spotQuery";

/**
 * "no" while the page's answer is not an agreement (declined, not asked, or a
 * withdrawal still being saved): the server then stores no text, whatever it
 * has stored. A "yes" is never sent: the server reads the agreement itself.
 */
export const browserConsentHeaders = (): Record<string, string> =>
  useConsentStore.getState().agreed === true ? {} : { [CONSENT_HEADER]: "no" };

// Headers of a call to the app's own API routes. The request id ends up in
// the server's error record and in the client's, so the two can be joined.
const jsonHeaders = (requestId: string) => ({
  "Content-Type": "application/json",
  [REQUEST_ID_HEADER]: requestId,
  ...browserConsentHeaders(),
});

export const fetchOSMData = async ({
  spotQuery,
  prompt,
  signal,
}: {
  spotQuery: SpotQuery;
  /** The user's sentence, recorded with a server-side error. */
  prompt?: string;
  /** Aborts the query when the user stops the search. */
  signal?: AbortSignal;
}): Promise<any> => {
  const requestId = newRequestId();
  const response = await fetch("/api/queryOSM", {
    method: "POST",
    headers: jsonHeaders(requestId),
    body: JSON.stringify({ spotQuery, prompt }),
    signal,
  });
  if (!response.ok) {
    throw await readApiError(response, UNKNOWN_ERROR, requestId);
  }
  return response.json();
};

export const fetchGeocodeApiData = async (
  address: string
): Promise<MapTilerFeature[] | null> => {
  if (!address) return null;

  try {
    const response = await fetch(
      `/api/geocode?address=${encodeURIComponent(address)}`
    );
    if (!response.ok) return null;

    const data = await response.json();
    return data.features;
  } catch (e) {
    console.log(e);
    return null;
  }
};

export const fetchNLToSpotQueryTransformation = async (
  naturalLanguagePrompt: string,
  signal?: AbortSignal
): Promise<any> => {
  const requestId = newRequestId();
  // A photo attached to the very first message (before any chat exists, so before ChatPanel's own
  // state can carry it): PromptInput sets it just ahead of the sentence that triggers this query
  // (lib/pendingPhoto.ts), taken once here so a retried query never resends it.
  const photo = takePendingPhoto();
  const response = await fetch("/api/transformSentence", {
    method: "POST",
    headers: jsonHeaders(requestId),
    // The country only reaches the chat API, for the self-harm reply's helplines.
    body: JSON.stringify({
      sentence: naturalLanguagePrompt,
      country: browserCountry(),
      ...(photo?.image ? { image: photo.image } : {}),
      ...(photo?.mapView ? { mapView: photo.mapView } : {}),
    }),
    signal,
  });

  if (!response.ok) {
    throw await readApiError(response, UNKNOWN_ERROR, requestId);
  }

  return response.json();
};

export const fetchChatTurn = async ({
  message,
  query,
  history,
  searchResult,
  image,
  imageObjects,
  mapView,
  signal,
}: {
  message: string;
  query: ChatQuery | null;
  history: ChatMessage[];
  /** What the last search found; the chat answers questions about it. */
  searchResult?: ChatSearchResult;
  /** SPOT_IMAGE_UPLOAD=on only: one photo, base64 (no data: prefix), already downscaled in the browser. */
  image?: string;
  /** The objects an earlier photo turn returned, sent back unchanged or with the user's picks. */
  imageObjects?: ImageObject[];
  /** The map's current view, [south, west, north, east]: the photo's area when the message and the query name none. */
  mapView?: [number, number, number, number] | null;
  /** Aborts the turn when the user stops it or starts a new chat. */
  signal?: AbortSignal;
}): Promise<ChatTurnResponse> => {
  const requestId = newRequestId();
  const response = await fetch("/api/transformSentence", {
    method: "POST",
    headers: jsonHeaders(requestId),
    body: JSON.stringify({
      sentence: message,
      query,
      history,
      country: browserCountry(),
      ...(searchResult ? { searchResult } : {}),
      ...(image ? { image } : {}),
      ...(imageObjects ? { imageObjects } : {}),
      ...(mapView ? { mapView } : {}),
    }),
    signal,
  });

  if (!response.ok) {
    throw await readApiError(response, UNKNOWN_ERROR, requestId);
  }

  return response.json();
};

export const validateSpotQuery = async (
  spotQuery: SpotQuery,
  prompt?: string
): Promise<any> => {
  const requestId = newRequestId();
  const response = await fetch("/api/validateQuery", {
    method: "POST",
    headers: jsonHeaders(requestId),
    body: JSON.stringify({ spotQuery, prompt }),
  });

  if (!response.ok) {
    throw await readApiError(response, "spotQueryInvalid", requestId);
  }

  return response.json();
};

// Through the app's server (/api/areas caches, paces and identifies
// the lookups; the browser called Nominatim itself).
export const searchNominatim = async (q: string): Promise<NominatimPlace[]> => {
  const params = new URLSearchParams({ q });

  const response = await fetch(`/api/areas?${params}`);
  if (!response.ok) {
    throw new Error("Failed to fetch areas");
  }
  return response.json();
};

// Nominatim asks for at most one request per second; a second lookup (a
// settlement known only as a point) waits that long.
export const NOMINATIM_PAUSE_MS = 1000;

/** The search areas for an area name, most likely first (lib/geocoding.ts). */
export const fetchAreas = async (
  area: string,
  pauseMs: number = NOMINATIM_PAUSE_MS
): Promise<NominatimArea[]> => {
  const results = await searchNominatim(area);
  return areaCandidates(area, results, async (q) => {
    await new Promise((resolve) => setTimeout(resolve, pauseMs));
    return searchNominatim(q);
  });
};

export const getSession = async (id: string) => {
  const auth = process.env.HTTP_BASIC_AUTH?.split(":") || [];
  const baseUrl =
    process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:3000";
  const params = new URLSearchParams({ id });

  const response = await fetch(`${baseUrl}/api/getSession?${params}`, {
    headers: {
      Authorization: `Basic ${btoa(`${auth[0] || ""}:${auth[1] || ""}`)}`,
    },
  });
  // An unknown or deleted link: the page shows "not found".
  if (response.status === 404) {
    return { props: { data: null, notFound: true } };
  }
  if (!response.ok) {
    throw new Error("Failed to fetch session");
  }

  const res = await response.json();
  return { props: { data: res.data, notFound: false } };
};

const fetchOSMValues = async (
  key: string,
  page: number,
  resultsPerPage: number
) => {
  const params = new URLSearchParams({
    key,
    page: String(page),
    rp: String(resultsPerPage),
    sortname: "count_ways",
    sortorder: "desc",
  });

  const response = await fetch(
    `${process.env.NEXT_PUBLIC_TAG_INFO_API}/key/values?${params}`
  );
  if (!response.ok) {
    throw new Error("Failed to fetch OSM values");
  }

  return response.json();
};

export const getOSMValueOptions = async (key: string) => {
  const resultsPerPage = 999;

  const initialData = await fetchOSMValues(key, 1, resultsPerPage);

  const options = initialData.data.map((option: any) => ({
    label: option.value,
    value: option.value,
  }));

  return options;
};

export const fetchTagInfo = async (key: string) => {
  const params = new URLSearchParams({
    key,
    rp: "200",
    sortname: "count_all",
    sortorder: "desc",
  });

  const response = await fetch(
    `${process.env.NEXT_PUBLIC_TAG_INFO_API}/key/values?${params}`
  );
  if (!response.ok) {
    throw new Error("Failed to fetch tag info");
  }

  return response.json();
};

export const trackError = async (
  payload: ClientErrorPayload
): Promise<{ status: string; id?: string } | undefined> => {
  try {
    const response = await fetch("/api/trackError", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...browserConsentHeaders() },
      body: JSON.stringify({
        route: typeof window !== "undefined" ? window.location.pathname : undefined,
        ...payload,
      }),
      keepalive: true,
    });
    return response.json();
  } catch (e) {
    // Reporting must never throw into the UI.
    console.error("trackError failed:", e);
    return undefined;
  }
};

/**
 * "Flagged by mistake?": sends the one message the user chose to send (never called without their
 * click), with what the chat said about it. Throws when it could not be stored.
 */
export const sendFlagReport = async ({
  message,
  refusal,
}: {
  message: string;
  refusal: ChatRefusal;
}): Promise<void> => {
  const requestId = newRequestId();
  const response = await fetch("/api/reportFlag", {
    method: "POST",
    headers: jsonHeaders(requestId),
    body: JSON.stringify({
      message,
      rule: refusal.rule,
      matched: refusal.matched,
      language: refusal.language,
    }),
  });
  if (!response.ok) throw await readApiError(response, UNKNOWN_ERROR, requestId);
};
