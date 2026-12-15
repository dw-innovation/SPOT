import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/errorReporting.server", () => ({
  persistErrorReport: vi.fn(async () => "stored"),
}));

import { proxyUpstream } from "@/lib/proxyUpstream";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("calls to the services carry the service token", () => {
  it("proxyUpstream sends a service token and no session token", async () => {
    vi.stubEnv("SERVICE_AUTH", "on");
    vi.stubEnv("SERVICE_TOKEN_SECRET", "invented-secret-0123456789");
    const seen: Record<string, string>[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        seen.push(init.headers as Record<string, string>);
        return new Response("{}", { status: 200 });
      })
    );
    await proxyUpstream({
      route: "/api/queryOSM",
      url: "http://query.invalid/run-spot-query",
      body: {},
      session: null,
    });
    const claims = JSON.parse(
      Buffer.from(seen[0].Authorization.split(".")[1], "base64url").toString()
    );
    expect(claims.sub).toBe("frontend");
    expect(seen[0].Authorization).not.toContain("session");
  });
});
