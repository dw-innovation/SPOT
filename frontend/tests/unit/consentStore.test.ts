import { afterEach, describe, expect, it, vi } from "vitest";

import useConsentStore from "@/stores/useConsentStore";

type Answer = { status: number; body?: unknown };

const stubFetch = (answers: Answer[]) => {
  const calls: { method: string; body?: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init: RequestInit = {}) => {
      calls.push({ method: init.method ?? "GET", body: init.body ? JSON.parse(String(init.body)) : undefined });
      const next = answers.shift() ?? { status: 200, body: {} };
      return new Response(JSON.stringify(next.body ?? {}), { status: next.status });
    })
  );
  return calls;
};

const reset = () =>
  useConsentStore.setState({ agreed: null, status: "idle", pending: null, error: null });

describe("the consent store in the browser", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    reset();
  });

  it("asks first (null), then keeps the answer the server stored", async () => {
    reset();
    stubFetch([{ status: 200, body: { agreed: null } }]);
    await useConsentStore.getState().load();
    expect(useConsentStore.getState()).toMatchObject({ agreed: null, status: "ready" });
    const calls = stubFetch([{ status: 200, body: { agreed: true } }]);
    await useConsentStore.getState().answer(true);
    expect(calls).toEqual([{ method: "POST", body: { agreed: true } }]);
    expect(useConsentStore.getState().agreed).toBe(true);
  });

  it("withdraws, and goes back to the old answer when the server cannot store the new one", async () => {
    useConsentStore.setState({ agreed: true, status: "ready" });
    stubFetch([{ status: 503 }]);
    await useConsentStore.getState().answer(false);
    expect(useConsentStore.getState().agreed).toBe(true);
    expect(useConsentStore.getState().error).toMatch(/could not be saved/);
    stubFetch([{ status: 200 }]);
    await useConsentStore.getState().answer(false);
    expect(useConsentStore.getState()).toMatchObject({ agreed: false, error: null });
  });

  it("keeps an answer given before sign-in and stores it once signed in", async () => {
    reset();
    stubFetch([{ status: 401 }]);
    await useConsentStore.getState().answer(false);
    expect(useConsentStore.getState()).toMatchObject({ agreed: false, pending: false });
    const calls = stubFetch([{ status: 200 }]);
    await useConsentStore.getState().load();
    expect(calls[0]).toEqual({ method: "POST", body: { agreed: false } });
    expect(useConsentStore.getState()).toMatchObject({ agreed: false, pending: null, status: "ready" });
  });
});
