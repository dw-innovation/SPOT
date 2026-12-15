import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

const findOne = vi.fn();
vi.mock("@/lib/db", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/db")>()),
  connectToDatabase: async () => ({ collection: () => ({ findOne }) }),
}));

import { getSession } from "@/lib/apiServices";

import { GET } from "../../src/app/api/getSession/route";

const request = (id: string) => new NextRequest(`http://localhost/api/getSession?id=${id}`);

describe("an unknown share link says so", () => {
  afterEach(() => {
    findOne.mockReset();
    vi.unstubAllGlobals();
  });

  it("answers 404 sessionNotFound for an id that is not stored", async () => {
    findOne.mockResolvedValue(null);
    const response = await GET(request("doesnotexist"));
    expect(response.status).toBe(404);
    expect(await response.json()).toMatchObject({ errorType: "sessionNotFound" });
  });

  it("still answers a stored session", async () => {
    findOne.mockResolvedValue({ id: "abc", settings: { data: { useSpotQueryStore: {} } } });
    const response = await GET(request("abc"));
    expect(response.status).toBe(200);
    expect((await response.json()).data).toEqual({ useSpotQueryStore: {} });
  });

  it("tells the page to show not found on a 404", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 404 })));
    await expect(getSession("doesnotexist")).resolves.toEqual({ props: { data: null, notFound: true } });
  });
});
