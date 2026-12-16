import { afterEach, describe, expect, it, vi } from "vitest";

// The consent's loose ends in the browser: a withdrawal that failed (or was still being saved) was silent.
import { browserConsentHeaders } from "@/lib/apiServices";
import { CONSENT_HEADER, CONSENT_VERSION_HEADER, consentHeaders } from "@/lib/consent";
import useConsentStore, { WITHDRAWAL_NOT_SAVED } from "@/stores/useConsentStore";

describe("the consent's loose ends", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    useConsentStore.setState({ agreed: null, status: "idle", pending: null, error: null, wordingChanged: false });
  });

  // The older wording and the browser's no against a stored yes are decided in the one API now (api/tests).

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

describe("the consent headers of a request", () => {
  it("say yes or no, and the wording's version only with an agreement", () => {
    expect(consentHeaders({ agreed: true, version: "v1" })).toEqual({
      [CONSENT_HEADER]: "yes",
      [CONSENT_VERSION_HEADER]: "v1",
    });
    expect(consentHeaders({ agreed: true })).toEqual({ [CONSENT_HEADER]: "yes" });
    expect(consentHeaders({ agreed: false, version: "v1" })).toEqual({ [CONSENT_HEADER]: "no" });
    expect(consentHeaders({ agreed: null })).toEqual({ [CONSENT_HEADER]: "no" });
    expect(consentHeaders(undefined)).toEqual({ [CONSENT_HEADER]: "no" });
  });
});
