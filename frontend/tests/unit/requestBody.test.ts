import { NextRequest } from "next/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next-auth", () => ({ getServerSession: async () => ({ user: { name: "tester" } }) }));
vi.mock("next-auth/jwt", () => ({ getToken: async () => "token" }));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
const proxyUpstream = vi.fn(async () => new Response("{}", { status: 200 }));
vi.mock("@/lib/proxyUpstream", () => ({ proxyUpstream: (...args: unknown[]) => proxyUpstream(...(args as [])) }));

import { createUpstreamRoute } from "@/lib/createUpstreamRoute";
import { readJsonObject } from "@/lib/requestBody";

const post = (body: string) =>
  new NextRequest("http://localhost/api/queryOSM", { method: "POST", body });

describe("a body that is not JSON is a 400, not an unrecorded 500", () => {
  it.each(["{not json", "", "[1, 2]", "null", '"text"'])("refuses %j", async (body) => {
    const result = await readJsonObject(post(body));
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.response.status).toBe(400);
      expect(await result.response.json()).toMatchObject({ errorType: "badRequest" });
    }
  });

  it("reads a JSON object", async () => {
    expect(await readJsonObject(post('{"spotQuery": {}}'))).toEqual({ ok: true, data: { spotQuery: {} } });
  });

  it("answers 400 in the proxied routes before calling the service", async () => {
    const route = createUpstreamRoute({ route: "/api/queryOSM", url: () => "http://osm.example" });
    const response = await route(post("{broken"));
    expect(response.status).toBe(400);
    expect(proxyUpstream).not.toHaveBeenCalled();
  });
});
