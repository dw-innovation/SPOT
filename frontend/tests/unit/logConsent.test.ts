import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeMongo } from "./helpers/fakeMongo";

// The user's agreement to store what they type (the logging decision of
// 27 Nov 2026): agree, decline, withdraw and give again, each followed by a
// request on both paths; the records are checked for text and `consent`.

const mongo = vi.hoisted(() => ({ current: undefined as unknown as ReturnType<typeof fakeMongo> }));
vi.mock("@/lib/mongoClient", () => ({ default: async () => mongo.current.client }));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
const user = vi.hoisted(() => ({ session: { user: { name: "Ann", email: "ann@example.org" } } as unknown }));
vi.mock("next-auth", () => ({ getServerSession: vi.fn(async () => user.session) }));
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn(async () => "session-token") }));

import { CONSENT_HEADER, CONSENT_VERSION, consentHeaderValue } from "@/lib/consent";
import { persistErrorReport } from "@/lib/errorReporting.server";
import { storesText } from "@/lib/requestLog.server";

import { GET as getConsent, POST as postConsent } from "../../src/app/api/consent/route";
import { POST as transform } from "../../src/app/api/transformSentence/route";

const SENTENCE = "a cafe next to a park in Bonn";
const IMR = {
  area: { type: "area", value: "Bonn" },
  edges: [],
  nodes: [{ id: 0, type: "nwr", name: "cafe", filters: [{ key: "amenity", operator: "=", value: "cafe" }] }],
};
const CHAT_ANSWER = {
  reply: "Cafes in Bonn.",
  query: { area: { type: "area", value: "Bonn" }, entities: [{ id: 0, name: "cafe" }], relations: [] },
  changed: true,
  history: [],
  refusal: null,
};

type Call = { url: string; headers: Record<string, string>; body: Record<string, unknown> };

// The NLP, the chat API and the tag search (the chat path's conversion).
const stubServices = (chatAnswer: unknown = CHAT_ANSWER) => {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const headers = Object.fromEntries(new Headers(init.headers).entries());
      calls.push({ url: String(url), headers, body: init.body ? JSON.parse(String(init.body)) : {} });
      if (String(url).includes("/chat")) return Response.json(chatAnswer);
      if (String(url).includes("tag")) {
        return Response.json([{ imr: [{ key: "amenity", operator: "=", value: "cafe" }], name: "cafe" }]);
      }
      return Response.json({ imr: IMR, status: "success" });
    })
  );
  return calls;
};

const post = (url: string, body: unknown) =>
  new NextRequest(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Request-ID": "req-12345678" },
    body: JSON.stringify(body),
  });

const answer = (agreed: boolean) => postConsent(post("http://spot.example/api/consent", { agreed }));
const send = (body: Record<string, unknown> = { sentence: SENTENCE }) =>
  transform(post("http://spot.example/api/transformSentence", body));
const lastRecord = () => mongo.current.docs("requests").at(-1)!;

describe("what users type is stored only with their agreement", () => {
  beforeEach(() => {
    mongo.current = fakeMongo();
    user.session = { user: { name: "Ann", email: "ann@example.org" } };
    vi.stubEnv("NLP_API", "http://nlp.example");
    vi.stubEnv("SPOT_CHAT_API", "");
    vi.stubEnv("REQUEST_LOG", "");
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it("reads the header as the services do: only yes is an agreement, no header is no", () => {
    expect(consentHeaderValue(true)).toBe("yes");
    expect(consentHeaderValue(false)).toBe("no");
    expect(consentHeaderValue(null)).toBe("no");
  });

  it("decides the text by REQUEST_LOG and the agreement", () => {
    expect(storesText({ consent: true }, {})).toBe(true);
    expect(storesText({ consent: false }, {})).toBe(false);
    expect(storesText({}, {})).toBe(false);
    expect(storesText({ consent: true }, { REQUEST_LOG: "meta" })).toBe(false);
    expect(storesText({ consent: true }, { REQUEST_LOG: "off" })).toBe(false);
    expect(storesText({ consent: false }, { REQUEST_LOG: "full" })).toBe(true);
    // A message declined as self-harm, never without the setting.
    expect(storesText({ consent: true, selfHarm: true }, {})).toBe(false);
    expect(storesText({ consent: false, selfHarm: true }, { REQUEST_LOG: "full" })).toBe(false);
    expect(storesText({ consent: true, selfHarm: true }, { LOG_SELF_HARM_TEXT: "on" })).toBe(false); // the setting is gone (Q)
  });

  it("keeps the answer per user, with its time and version, and refuses without a session", async () => {
    expect(await (await getConsent()).json()).toMatchObject({ agreed: null });
    expect((await answer(true)).status).toBe(200);
    expect(await (await getConsent()).json()).toMatchObject({ agreed: true, version: CONSENT_VERSION });
    const [stored] = mongo.current.docs("consents");
    expect(stored).toMatchObject({ agreed: true, version: CONSENT_VERSION });
    expect(stored.date).toBeInstanceOf(Date);
    // a pseudonymous id, never the account name
    expect(JSON.stringify(stored)).not.toContain("ann@example.org");
    expect((await postConsent(post("http://spot.example/api/consent", { agreed: "yes" }))).status).toBe(400);
    user.session = null;
    expect((await getConsent()).status).toBe(401);
    expect((await answer(true)).status).toBe(401);
  });

  it("one-shot: agree, decline, withdraw and give again", async () => {
    const calls = stubServices();
    const log = vi.spyOn(console, "log").mockImplementation(() => undefined);

    // not asked yet: no text, header no
    await send();
    expect(calls.at(-1)!.headers[CONSENT_HEADER.toLowerCase()]).toBe("no");
    expect(lastRecord()).toMatchObject({ path: "oneshot", consent: false, promptChars: SENTENCE.length });
    expect(lastRecord().prompt).toBeUndefined();
    expect(lastRecord().query).toBeUndefined();

    await answer(true);
    await send();
    expect(calls.at(-1)!.headers[CONSENT_HEADER.toLowerCase()]).toBe("yes");
    // the NLP stores the wording's version too
    expect(calls.at(-1)!.headers["x-spot-log-consent-version"]).toBe(CONSENT_VERSION);
    expect(lastRecord()).toMatchObject({ consent: true, consentVersion: CONSENT_VERSION, prompt: SENTENCE });
    expect(lastRecord().query).toBeDefined();

    await answer(false); // withdrawn
    await send();
    expect(calls.at(-1)!.headers[CONSENT_HEADER.toLowerCase()]).toBe("no");
    expect(calls.at(-1)!.headers["x-spot-log-consent-version"]).toBeUndefined();
    expect(lastRecord()).toMatchObject({ consent: false });
    expect(lastRecord().prompt).toBeUndefined();

    await answer(true); // given again
    await send();
    expect(lastRecord()).toMatchObject({ consent: true, prompt: SENTENCE });

    // the platform log got the body (the prompt) only twice, with the agreement
    const printed = log.mock.calls.filter((args) => JSON.stringify(args).includes(SENTENCE));
    expect(printed).toHaveLength(2);
    // the earlier records keep what they had: only the agreed ones hold text
    const texts = mongo.current.docs("requests").map((r) => r.prompt ?? null);
    expect(texts).toEqual([null, SENTENCE, null, SENTENCE]);
  });

  it("chat: agree, decline, withdraw and give again; the chat gets the header and the country", async () => {
    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    vi.stubEnv("TAG_SEARCH_API", "http://tag.example");
    const calls = stubServices();
    const log = vi.spyOn(console, "log").mockImplementation(() => undefined);
    const chatCall = () => calls.filter((c) => c.url.includes("/chat")).at(-1)!;

    await answer(false);
    await send({ sentence: SENTENCE, country: "de" });
    expect(chatCall().headers[CONSENT_HEADER.toLowerCase()]).toBe("no");
    expect(chatCall().body.country).toBe("DE");
    expect(lastRecord()).toMatchObject({ path: "chat", consent: false });
    expect(lastRecord().prompt).toBeUndefined();

    await answer(true);
    await send({ sentence: SENTENCE, country: "Germany" });
    expect(chatCall().headers[CONSENT_HEADER.toLowerCase()]).toBe("yes");
    expect(chatCall().body.country).toBeUndefined();
    expect(lastRecord()).toMatchObject({ consent: true, prompt: SENTENCE });

    await answer(false);
    await send();
    expect(lastRecord().prompt).toBeUndefined();
    await answer(true);
    await send();
    expect(lastRecord().prompt).toBe(SENTENCE);

    expect(log.mock.calls.filter((args) => JSON.stringify(args).includes(SENTENCE))).toHaveLength(2);
  });

  it("a message declined as self-harm is stored without text even with the agreement", async () => {
    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    const log = vi.spyOn(console, "log").mockImplementation(() => undefined);
    const logged = () => log.mock.calls.filter((args) => JSON.stringify(args).includes("a message in distress"));
    await answer(true);
    const refusal = { category: "self_harm", locked: true, url: "https://findahelpline.com", helplines: [] };
    const calls = stubServices({ ...CHAT_ANSWER, changed: false, refusal, query: { area: { type: "bbox" }, entities: [] } });
    const response = await send({ sentence: "a message in distress" });
    expect(response.status).toBe(200);
    expect(lastRecord()).toMatchObject({ consent: true, refusal: "self_harm" });
    expect(lastRecord().prompt).toBeUndefined();
    // RM pkg5: a declined message is never converted into a search (no tag search call)
    expect(calls.map((c) => c.url)).toEqual(["http://chat.example/chat"]);
    expect((await response.json()).imr.nodes).toEqual([]);
    // nor in the platform log (it was printed before the refusal was known)
    expect(logged()).toHaveLength(0);
    // the chat's rate limit counts per user
    expect(calls[0].headers["x-spot-user"]).toBe(lastRecord().userId);

    // not even a setting brings the text back
    vi.stubEnv("LOG_SELF_HARM_TEXT", "on");
    await send({ sentence: "a message in distress" });
    expect(lastRecord().prompt).toBeUndefined();
    expect(logged()).toHaveLength(0);
  });

  it("an error record keeps the prompt and the search only with the agreement", async () => {
    const report = {
      errorType: "upstreamError",
      severity: "error" as const,
      source: "server" as const,
      prompt: SENTENCE,
      spotQuery: IMR,
      message: `imrInvalid: no bundle for '${SENTENCE}'`,
      stack: `Error: no bundle for '${SENTENCE}'\n    at route`,
      status: 502,
      userId: "u1",
    };
    await persistErrorReport(report);
    await mongo.current.client.db().collection("consents").updateOne(
      { _id: "u1" },
      { $set: { agreed: true, version: CONSENT_VERSION, date: new Date() } },
      { upsert: true }
    );
    await persistErrorReport(report);
    const [without, withText] = mongo.current.docs("errors");
    expect(without).toMatchObject({ consent: false });
    expect(without.prompt).toBeUndefined();
    expect(without.spotQuery).toBeUndefined();
    // the message and the stack can quote the user's text
    expect(without.message).toBeUndefined();
    expect(without.stack).toBeUndefined();
    expect(without).toMatchObject({ errorType: "upstreamError", status: 502 });
    expect(JSON.stringify(without)).not.toContain(SENTENCE);
    expect(withText).toMatchObject({ consent: true, prompt: SENTENCE, consentVersion: CONSENT_VERSION });
    expect(withText.message).toContain(SENTENCE);
  });

  it("a sentence over 2,000 characters is refused before a service is asked", async () => {
    const calls = stubServices();
    const response = await send({ sentence: "x".repeat(2_001) });
    expect(response.status).toBe(400);
    expect(await response.json()).toMatchObject({ message: "promptTooLong" });
    vi.stubEnv("SPOT_CHAT_API", "http://chat.example");
    expect((await send({ sentence: "x".repeat(2_001) })).status).toBe(400);
    expect(calls).toHaveLength(0);
  });
});
