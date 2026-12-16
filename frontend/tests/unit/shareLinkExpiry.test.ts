import { afterEach, describe, expect, it, vi } from "vitest";

import { DEFAULT_SESSION_TTL_DAYS, sessionExpired, sessionTtlDays } from "@/lib/db";

const DAY = 86_400_000;

// The routes (/api/saveSession keeps the owner's pseudonymous id, /api/getSession says an expired link is gone) are
// in the one API now: api/tests/test_web.py runs these cases against it.

describe("share links expire and have an owner", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("reads SESSION_TTL_DAYS: 30 days by default, keep for no expiry", () => {
    expect(DEFAULT_SESSION_TTL_DAYS).toBe(30);
    expect(sessionTtlDays({})).toBe(30);
    expect(sessionTtlDays({ SESSION_TTL_DAYS: "7" })).toBe(7);
    expect(sessionTtlDays({ SESSION_TTL_DAYS: "keep" })).toBeUndefined();
    expect(() => sessionTtlDays({ SESSION_TTL_DAYS: "0" })).toThrow(/SESSION_TTL_DAYS/);   // 27a: refused, not 30
    const now = new Date("2026-11-27T12:00:00Z");
    expect(sessionExpired(new Date(now.getTime() - 31 * DAY), now, {})).toBe(true);
    expect(sessionExpired(new Date(now.getTime() - 29 * DAY), now, {})).toBe(false);
    expect(sessionExpired(new Date(now.getTime() - 400 * DAY), now, { SESSION_TTL_DAYS: "keep" })).toBe(false);
  });
});
