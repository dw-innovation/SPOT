import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiErrors";
import { fetchOSMData, validateSpotQuery } from "@/lib/apiServices";
import { crashContext } from "@/lib/errorContext";
import { queryRequest, REQUEST_ID_HEADER, requestIdFrom } from "@/lib/requestContext";
import useSpotQueryStore from "@/stores/useSpotQueryStore";
import { SpotQuery } from "@/types/spotQuery";

const QUERY: SpotQuery = {
  area: { type: "area", value: "Bonn" },
  edges: [],
  nodes: [
    {
      id: 0,
      type: "nwr",
      name: "cafe",
      display_name: "cafes",
      filters: [{ key: "amenity", operator: "=", value: "cafe" }],
    },
  ],
};

type Call = { url: string; init: RequestInit };

const recordFetch = (status: number, body: unknown) => {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify(body), { status });
    })
  );
  return calls;
};

describe("errors carry the prompt and one request id on both sides", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("takes a sane request id from the header, else makes one", () => {
    expect(requestIdFrom(new Headers({ [REQUEST_ID_HEADER]: "e2e-run-42" }))).toBe("e2e-run-42");
    const made = requestIdFrom(new Headers({ [REQUEST_ID_HEADER]: "bad id!" }));
    expect(made).toMatch(/^[A-Za-z0-9-]{8,64}$/);
    expect(requestIdFrom(new Headers())).not.toBe(requestIdFrom(new Headers()));
  });

  it("reads the query and the prompt from the route's body, old and new form", () => {
    expect(queryRequest({ spotQuery: QUERY, prompt: "cafes in Bonn" })).toEqual({
      spotQuery: QUERY,
      prompt: "cafes in Bonn",
    });
    expect(queryRequest(QUERY as unknown as Record<string, unknown>)).toEqual({
      spotQuery: QUERY,
      prompt: undefined,
    });
  });

  it("sends the prompt and a request id with the query, and the error keeps the id", async () => {
    const calls = recordFetch(504, { status: "error", errorType: "queryTimeout", requestId: "r-1" });
    const error = await fetchOSMData({ spotQuery: QUERY, prompt: "cafes in Bonn" }).catch(
      (e: unknown) => e
    );
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).requestId).toBe("r-1");
    const sent = JSON.parse(String(calls[0].init.body));
    expect(sent).toEqual({ spotQuery: QUERY, prompt: "cafes in Bonn" });
    expect(new Headers(calls[0].init.headers).get(REQUEST_ID_HEADER)).toMatch(/^[A-Za-z0-9-]{8,64}$/);
  });

  it("validates with the prompt too", async () => {
    const calls = recordFetch(200, { status: "success" });
    await validateSpotQuery(QUERY, "cafes in Bonn");
    expect(JSON.parse(String(calls[0].init.body)).prompt).toBe("cafes in Bonn");
  });

  // The server side (an error recorded with the prompt and the request id) is in the one API now.

  it("gives a crash report the prompt and the query", () => {
    useSpotQueryStore.setState({ naturalLanguageSentence: "cafes in Bonn", spotQuery: QUERY });
    expect(crashContext()).toEqual({ prompt: "cafes in Bonn", spotQuery: QUERY });
  });
});
