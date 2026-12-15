import { describe, expect, it, vi } from "vitest";

// A database that never answers (every sentence waited for the
// driver's 30 s server selection when MongoDB was down).
vi.mock("@/lib/mongoClient", () => ({ default: () => new Promise(() => undefined) }));

import { LOG_WAIT_MS, logRequest } from "@/lib/requestLog.server";

describe("the request log never holds up the answer for long", () => {
  it("returns after LOG_WAIT_MS when the database does not answer", async () => {
    const started = Date.now();
    await logRequest(
      { route: "/api/transformSentence", path: "oneshot", requestId: "abcdefgh", status: 200, durationMs: 5, prompt: "x" },
      { REQUEST_LOG: "meta" }
    );
    const waited = Date.now() - started;
    expect(waited).toBeGreaterThanOrEqual(LOG_WAIT_MS - 50);
    expect(waited).toBeLessThan(LOG_WAIT_MS + 1_000);
  }, 10_000);
});
