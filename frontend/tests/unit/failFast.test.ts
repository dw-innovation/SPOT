import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/mongoClient", () => ({
  default: async () => ({
    db: () => ({
      collection: () => ({ createIndexes: async () => [], createIndex: async () => "ok", insertOne: async () => ({}) }),
      command: async () => ({ ok: 1 }),
    }),
  }),
}));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
vi.mock("next-auth", () => ({
  getServerSession: vi.fn(async () => ({ user: { name: "Ann", email: "ann@example.org" } })),
}));
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn(async () => "session-token") }));

import {
  DEFAULT_TAG_SEARCH_TIMEOUT_MS,
  DEFAULT_UPSTREAM_TIMEOUT_MS,
  isTimeoutError,
  tagSearchTimeoutMs,
  upstreamTimeoutMs,
} from "@/lib/upstreamTimeout";

import { POST as queryOsm } from "../../src/app/api/queryOSM/route";
import { POST as transform } from "../../src/app/api/transformSentence/route";

const post = (url: string, body: unknown) =>
  new NextRequest(`http://spot.example${url}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Request-ID": "req-12345678" },
    body: JSON.stringify(body),
  });

const timeout = () => Object.assign(new Error("The operation was aborted due to timeout"), { name: "TimeoutError" });

describe("a service that does not answer ends the call before the platform's 60 s", () => {
  beforeEach(() => {
    vi.stubEnv("NLP_API", "http://nlp.example");
    vi.stubEnv("OSM_API", "http://osm.example");
    vi.stubEnv("SPOT_CHAT_API", "");
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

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

  it("every call to a service carries the abort signal, and a timeout is a 504 named timeout", async () => {
    const calls: RequestInit[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        calls.push(init);
        throw timeout();
      })
    );
    const answer = await queryOsm(post("/api/queryOSM", { area: {}, nodes: [], edges: [] }));
    expect(answer.status).toBe(504);
    expect(await answer.json()).toMatchObject({ errorType: "timeout" });
    expect(calls[0].signal).toBeInstanceOf(AbortSignal);
  });

  it("the chat path: a chat API that does not answer is a 504 timeout", async () => {
    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    vi.stubGlobal("fetch", vi.fn(async () => { throw timeout(); }));
    const answer = await transform(post("/api/transformSentence", { sentence: "cafes in Bonn" }));
    expect(answer.status).toBe(504);
    expect((await answer.json()).message).toBe("timeout");
  });

  it("the chat path: a tag search that is down or not JSON is a 503 tagSearchUnavailable, not a 500", async () => {
    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    const chatAnswer = {
      reply: "ok",
      query: { area: { type: "area", value: "Bonn" }, entities: [{ id: 0, type: "nwr", name: "cafe" }], relations: [] },
    };
    for (const tagSearch of [
      () => new Response("down", { status: 503 }),
      () => new Response("<html>not json</html>", { status: 200 }),
      () => { throw timeout(); },
    ]) {
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) =>
          String(url).includes("chat.example") ? new Response(JSON.stringify(chatAnswer)) : tagSearch()
        )
      );
      const answer = await transform(post("/api/transformSentence", { sentence: "cafes in Bonn" }));
      expect(answer.status).toBe(503);
      expect(await answer.json()).toMatchObject({ errorType: "tagSearchUnavailable" });
    }
  });
});
