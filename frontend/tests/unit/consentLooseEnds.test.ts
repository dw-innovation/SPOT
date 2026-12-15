import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeMongo } from "./helpers/fakeMongo";

// The consent's loose ends: the feedback thumbs saved the sentence and
// the search without the agreement, an agreement to an older wording still
// counted, and a withdrawal that failed (or was still being saved) was silent.

const mongo = vi.hoisted(() => ({ current: undefined as unknown as ReturnType<typeof fakeMongo> }));
vi.mock("@/lib/mongoClient", () => ({ default: async () => mongo.current.client }));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
const user = vi.hoisted(() => ({ session: { user: { name: "Ann", email: "ann@example.org" } } as unknown }));
vi.mock("next-auth", () => ({ getServerSession: vi.fn(async () => user.session) }));
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn(async () => "session-token") }));

import { browserConsentHeaders } from "@/lib/apiServices";
import { CONSENT_HEADER, CONSENT_VERSION } from "@/lib/consent";
import { answerToShow, hasAgreed, requestConsent } from "@/lib/consent.server";
import useConsentStore, { WITHDRAWAL_NOT_SAVED } from "@/stores/useConsentStore";

import { GET as getConsent, POST as postConsent } from "../../src/app/api/consent/route";
import { POST as saveFeedback } from "../../src/app/api/saveFeedback/route";
import { POST as transform } from "../../src/app/api/transformSentence/route";

const SENTENCE = "a cafe next to a park in Bonn";
const COMMENT = "the map was slow near the river";
const IMR = {
  area: { type: "area", value: "Bonn" },
  edges: [],
  nodes: [{ id: 0, type: "nwr", name: "cafe", filters: [{ key: "amenity", operator: "=", value: "cafe" }] }],
};

const post = (url: string, body: unknown, headers: Record<string, string> = {}) =>
  new NextRequest(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Request-ID": "req-12345678", ...headers },
    body: JSON.stringify(body),
  });

const answer = (agreed: boolean) => postConsent(post("http://spot.example/api/consent", { agreed }));
const send = (headers: Record<string, string> = {}) =>
  transform(post("http://spot.example/api/transformSentence", { sentence: SENTENCE }, headers));
const lastRecord = () => mongo.current.docs("requests").at(-1)!;
const feedback = (headers: Record<string, string> = {}) =>
  saveFeedback(
    post(
      "http://spot.example/api/saveFeedback",
      { data: { sessionLink: "abc123", feedback: false, text: COMMENT, feedbackId: "f1" } },
      headers
    )
  );

describe("the consent's loose ends", () => {
  beforeEach(() => {
    mongo.current = fakeMongo();
    user.session = { user: { name: "Ann", email: "ann@example.org" } };
    vi.stubEnv("NLP_API", "http://nlp.example");
    vi.stubEnv("SPOT_CHAT_API", "");
    vi.stubEnv("REQUEST_LOG", "");
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ imr: IMR, status: "success" })));
    vi.spyOn(console, "log").mockImplementation(() => undefined);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
    useConsentStore.setState({ agreed: null, status: "idle", pending: null, error: null, wordingChanged: false });
  });

  it("feedback without the agreement keeps the thumbs only: no share link, no comment", async () => {
    await answer(false);
    expect((await feedback()).status).toBe(200);
    const [record] = mongo.current.docs("feedback");
    expect(record).toMatchObject({ consent: false, feedback: { data: { feedback: false, feedbackId: "f1" } } });
    expect(JSON.stringify(record)).not.toContain(COMMENT);
    expect(JSON.stringify(record)).not.toContain("abc123");
  });

  it("feedback with the agreement keeps the share link and the comment, and says so", async () => {
    await answer(true);
    await feedback();
    const [record] = mongo.current.docs("feedback");
    expect(record).toMatchObject({
      consent: true,
      consentVersion: CONSENT_VERSION,
      feedback: { data: { sessionLink: "abc123", text: COMMENT } },
    });
    // ... but not while the page says "no" (a withdrawal being saved)
    await feedback({ [CONSENT_HEADER]: "no" });
    expect(JSON.stringify(mongo.current.docs("feedback").at(-1))).not.toContain(COMMENT);
  });

  it("an agreement to an older wording does not count and is asked again", async () => {
    const stored = { _id: "x", agreed: true, version: "older", date: new Date() };
    expect(hasAgreed(stored)).toBe(false);
    expect(answerToShow(stored)).toBeNull();
    expect(answerToShow({ ...stored, agreed: false })).toBe(false); // a refusal holds
    expect(hasAgreed({ ...stored, version: CONSENT_VERSION })).toBe(true);

    await answer(true);
    const doc = mongo.current.docs("consents").find((d) => d._id !== "x")!;
    doc.version = "draft-older";
    expect(await (await getConsent()).json()).toMatchObject({ agreed: null, wordingChanged: true });
    await send();
    expect(lastRecord()).toMatchObject({ consent: false });
    expect(lastRecord().prompt).toBeUndefined();
    await answer(true); // answered again, to the current wording
    expect(await (await getConsent()).json()).toMatchObject({ agreed: true, wordingChanged: false });
    await send();
    expect(lastRecord()).toMatchObject({ consent: true, prompt: SENTENCE });
  });

  it("the browser's no wins over a stored yes; its yes never over a stored no", async () => {
    const stored = { _id: "x", agreed: true, version: CONSENT_VERSION, date: new Date() };
    expect(requestConsent(stored, new Headers({ [CONSENT_HEADER]: "no" })).agreed).toBe(false);
    expect(requestConsent(stored, new Headers()).agreed).toBe(true);
    expect(requestConsent({ ...stored, agreed: false }, new Headers({ [CONSENT_HEADER]: "yes" })).agreed).toBe(false);

    await answer(true);
    await send({ [CONSENT_HEADER]: "no" });
    expect(lastRecord()).toMatchObject({ consent: false });
    expect(lastRecord().prompt).toBeUndefined();
    await answer(false);
    await send({ [CONSENT_HEADER]: "yes" });
    expect(lastRecord().prompt).toBeUndefined();
  });

  it("a withdrawal counts at once in the browser, and a failed one is said plainly", async () => {
    useConsentStore.setState({ agreed: true, status: "ready" });
    expect(browserConsentHeaders()).toEqual({});
    let release: (r: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => (release = resolve))));
    const saving = useConsentStore.getState().answer(false);
    // while it saves, every request already says no
    expect(browserConsentHeaders()).toEqual({ [CONSENT_HEADER]: "no" });
    release(new Response("{}", { status: 503 }));
    expect(await saving).toBe(false);
    expect(useConsentStore.getState()).toMatchObject({ agreed: true, error: WITHDRAWAL_NOT_SAVED });
    expect(browserConsentHeaders()).toEqual({});
    // not answered yet, or declined: no
    useConsentStore.setState({ agreed: null });
    expect(browserConsentHeaders()).toEqual({ [CONSENT_HEADER]: "no" });
  });
});
