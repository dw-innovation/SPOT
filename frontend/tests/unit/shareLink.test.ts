import { afterEach, describe, expect, it, vi } from "vitest";

import { getSession } from "@/lib/apiServices";

// The route itself (/api/getSession: 404 sessionNotFound for an unknown id, the stored data otherwise) is in the
// one API now: api/tests/test_web.py runs these cases against it.

describe("an unknown share link says so", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("tells the page to show not found on a 404", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 404 })));
    await expect(getSession("doesnotexist")).resolves.toEqual({ props: { data: null, notFound: true } });
  });
});
