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

import type { Session } from "next-auth";

import { anonymizeUser } from "@/lib/anonymizeUser";
import { browserConsentHeaders } from "@/lib/apiServices";
import { CONSENT_HEADER, CONSENT_VERSION } from "@/lib/consent";
import { answerToShow, hasAgreed, requestConsent, StoredConsent, writeConsent } from "@/lib/consent.server";
import useConsentStore, { WITHDRAWAL_NOT_SAVED } from "@/stores/useConsentStore";

import { POST as transform } from "../../src/app/api/transformSentence/route";

const SENTENCE = "a cafe next to a park in Bonn";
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

// The answer as /api/consent stores it (that route and /api/saveFeedback are in the one API now: api/tests/test_web.py
// runs their cases, the feedback with and without the agreement and the consent's wordingChanged among them).
const answer = (agreed: boolean) => writeConsent(anonymizeUser(user.session as Session)!, agreed);
const send = (headers: Record<string, string> = {}) =>
  transform(post("http://spot.example/api/transformSentence", { sentence: SENTENCE }, headers));
const lastRecord = () => mongo.current.docs("requests").at(-1)!;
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

  it("an agreement to an older wording does not count and is asked again", async () => {
    const stored = { _id: "x", agreed: true, version: "older", date: new Date() };
    expect(hasAgreed(stored)).toBe(false);
    expect(answerToShow(stored)).toBeNull();
    expect(answerToShow({ ...stored, agreed: false })).toBe(false); // a refusal holds
    expect(hasAgreed({ ...stored, version: CONSENT_VERSION })).toBe(true);

    await answer(true);
    const doc = mongo.current.docs("consents").find((d) => d._id !== "x")!;
    doc.version = "draft-older";
    expect(answerToShow(doc as StoredConsent)).toBeNull();
    await send();
    expect(lastRecord()).toMatchObject({ consent: false });
    expect(lastRecord().prompt).toBeUndefined();
    await answer(true); // answered again, to the current wording
    expect(answerToShow(mongo.current.docs("consents").find((d) => d._id !== "x") as StoredConsent)).toBe(true);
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
