import { describe, expect, it } from "vitest";

import {
  DEFAULT_TAG_SEARCH_TIMEOUT_MS,
  DEFAULT_UPSTREAM_TIMEOUT_MS,
  isTimeoutError,
  tagSearchTimeoutMs,
  upstreamTimeoutMs,
} from "@/lib/upstreamTimeout";

const timeout = () => Object.assign(new Error("The operation was aborted due to timeout"), { name: "TimeoutError" });

describe("a service that does not answer ends the call before the platform's 60 s", () => {
  it("the abort is 50 s by default and the tag search's 10 s, both settable", () => {
    expect(DEFAULT_UPSTREAM_TIMEOUT_MS).toBe(50_000);
    expect(upstreamTimeoutMs({})).toBe(50_000);
    expect(upstreamTimeoutMs({ UPSTREAM_TIMEOUT_MS: "20000" })).toBe(20_000);
    expect(upstreamTimeoutMs({ UPSTREAM_TIMEOUT_MS: "0" })).toBe(50_000);
    expect(upstreamTimeoutMs({ UPSTREAM_TIMEOUT_MS: "soon" })).toBe(50_000);
    expect(tagSearchTimeoutMs({})).toBe(DEFAULT_TAG_SEARCH_TIMEOUT_MS);
    expect(isTimeoutError(timeout())).toBe(true);
    expect(isTimeoutError(new Error("x"))).toBe(false);
  });

  // The calls to a service and their 504 / 503 answers are in the one API now (api/tests).
});
