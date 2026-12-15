import { afterEach, describe, expect, it, vi } from "vitest";

import { saveSession } from "@/lib/sessions";

const store = (name: string, state: Record<string, unknown>) => ({
  name,
  getState: () => state,
});

const STORES = [
  store("useSpotQueryStore", { naturalLanguageSentence: "cafes in Bonn" }),
];

const answer = (status: number, body: unknown) =>
  vi.fn(async () => new Response(JSON.stringify(body), { status }));

describe("saving a session checks the answer", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns the link of a saved session", async () => {
    vi.stubGlobal("window", { location: { origin: "https://spot.example" } });
    vi.stubGlobal("fetch", answer(200, { status: "success", id: "abc123" }));
    await expect(saveSession(STORES)).resolves.toBe("https://spot.example/abc123");
  });

  it.each([
    [500, { status: "error", message: "errorAddingData" }],
    [401, { status: "error", message: "unauthenticated" }],
    [200, { status: "success" }],
  ])("fails on a %i answer %j instead of giving a link to /undefined", async (status, body) => {
    vi.stubGlobal("window", { location: { origin: "https://spot.example" } });
    vi.stubGlobal("fetch", answer(status, body));
    await expect(saveSession(STORES)).rejects.toThrow();
  });

  it("fails when the answer is not JSON", async () => {
    vi.stubGlobal("window", { location: { origin: "https://spot.example" } });
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>502</html>", { status: 502 })));
    await expect(saveSession(STORES)).rejects.toThrow();
  });
});
