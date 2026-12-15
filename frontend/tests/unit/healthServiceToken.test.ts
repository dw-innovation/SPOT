import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/db", () => ({
  connectToDatabase: vi.fn(async () => ({ command: vi.fn(async () => ({})) })),
}));

import { runHealthChecks } from "@/lib/health";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("the deep health check signs its calls to the services", () => {
  it("sends the service token to the NLP and the query API", async () => {
    vi.stubEnv("SERVICE_AUTH", "on");
    vi.stubEnv("SERVICE_TOKEN_SECRET", "invented-secret-0123456789");
    vi.stubEnv("NLP_API", "http://nlp.invalid");
    vi.stubEnv("OSM_API", "http://query.invalid");
    const seen: Record<string, string | undefined> = {};
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        const headers = init.headers as Record<string, string>;
        seen[url] = headers?.Authorization;
        return new Response(JSON.stringify({ status: "success" }), { status: 200 });
      })
    );
    const report = await runHealthChecks(true);
    expect(report.status).toBe("ok");
    expect(seen["http://nlp.invalid/health"]).toMatch(/^Bearer \S+\.\S+\.\S+$/);
    expect(seen["http://query.invalid/validate-spot-query"]).toMatch(/^Bearer /);
  });
});
