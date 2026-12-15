import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const inserted: { collection: string; doc: Record<string, unknown> }[] = [];
vi.mock("@/lib/mongoClient", () => ({
  default: async () => ({
    db: () => ({
      collection: (collection: string) => ({
        createIndexes: async () => [],
        createIndex: async () => "ok",
        insertOne: async (doc: Record<string, unknown>) => {
          inserted.push({ collection, doc });
          return { acknowledged: true };
        },
      }),
    }),
  }),
}));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
vi.mock("next-auth", () => ({
  getServerSession: vi.fn(async () => ({ user: { name: "Ann", email: "ann@example.org" } })),
}));
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn(async () => "session-token") }));

import { requestLogMode } from "@/lib/requestLog.server";

const IMR = {
  area: { type: "area", value: "Bonn", geometry: { type: "Polygon", coordinates: [[[7, 50], [7.1, 50], [7.1, 50.1], [7, 50]]] } },
  edges: [],
  nodes: [{ id: 0, type: "nwr", name: "cafe", filters: [{ key: "amenity", operator: "=", value: "cafe" }] }],
};

const stubService = (status: number, answer: unknown) =>
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(answer), { status }))
  );

const post = (sentence: string) =>
  new NextRequest("http://spot.example/api/transformSentence", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Request-ID": "req-12345678" },
    body: JSON.stringify({ sentence }),
  });

const requests = () => inserted.filter((i) => i.collection === "requests").map((i) => i.doc);

describe("every sentence turned into a search leaves one request record", () => {
  beforeEach(() => {
    inserted.length = 0;
    vi.stubEnv("NLP_API", "http://nlp.example");
    vi.stubEnv("SPOT_CHAT_API", "");
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("reads REQUEST_LOG, consent by default (meta before)", () => {
    expect(requestLogMode({})).toBe("consent");
    expect(requestLogMode({ REQUEST_LOG: "FULL" })).toBe("full");
    expect(requestLogMode({ REQUEST_LOG: "off" })).toBe("off");
    expect(requestLogMode({ REQUEST_LOG: "meta" })).toBe("meta");
    expect(requestLogMode({ REQUEST_LOG: "yes" })).toBe("consent");
  });

  it("one-shot path, meta: time, path, status, duration and ids, but no text", async () => {
    stubService(200, { imr: IMR });
    const { POST } = await import("../../src/app/api/transformSentence/route");
    await POST(post("cafes in Bonn"));
    expect(requests()).toHaveLength(1);
    const [doc] = requests();
    expect(doc).toMatchObject({
      route: "/api/transformSentence",
      path: "oneshot",
      requestId: "req-12345678",
      status: 200,
      ok: true,
      promptChars: 13,
    });
    expect(doc.userId).toMatch(/^[0-9a-f]{16}$/);
    expect(doc.date).toBeInstanceOf(Date);
    expect(typeof doc.durationMs).toBe("number");
    expect(JSON.stringify(doc)).not.toContain("cafes in Bonn");
    expect(doc).not.toHaveProperty("query");
  });

  it("one-shot path, an error answer keeps the service's error type", async () => {
    stubService(503, { status: "error", errorType: "modelUnavailable", message: "x" });
    const { POST } = await import("../../src/app/api/transformSentence/route");
    await POST(post("cafes in Bonn"));
    expect(requests()[0]).toMatchObject({ path: "oneshot", status: 503, ok: false, errorType: "modelUnavailable" });
  });

  it("full: also the prompt and the search, its area as a box", async () => {
    vi.stubEnv("REQUEST_LOG", "full");
    stubService(200, { imr: IMR });
    const { POST } = await import("../../src/app/api/transformSentence/route");
    await POST(post("cafes in Bonn"));
    const [doc] = requests();
    expect(doc.prompt).toBe("cafes in Bonn");
    expect(doc.query).toMatchObject({ area: { value: "Bonn", geometry: { summarised: true, points: 4 } } });
  });

  it("off: nothing is written", async () => {
    vi.stubEnv("REQUEST_LOG", "off");
    stubService(200, { imr: IMR });
    const { POST } = await import("../../src/app/api/transformSentence/route");
    await POST(post("cafes in Bonn"));
    expect(requests()).toHaveLength(0);
  });

  it("chat path: a failed turn is recorded too", async () => {
    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    stubService(502, { detail: "the language model could not be reached" });
    const { POST } = await import("../../src/app/api/transformSentence/route");
    const response = await POST(post("cafes in Bonn"));
    expect(response.status).toBe(502);
    expect(requests()).toHaveLength(1);
    expect(requests()[0]).toMatchObject({ path: "chat", status: 502, errorType: "upstreamError", requestId: "req-12345678" });
  });
});
