import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fakeMongo } from "./helpers/fakeMongo";

const mongo = vi.hoisted(() => ({ current: undefined as unknown as ReturnType<typeof fakeMongo> }));
vi.mock("@/lib/mongoClient", () => ({ default: async () => mongo.current.client }));
vi.mock("@/lib/auth", () => ({ authOptions: {} }));
vi.mock("next-auth", () => ({
  getServerSession: vi.fn(async () => ({ user: { name: "Ann", email: "ann@example.org" } })),
}));

import { DEFAULT_SESSION_TTL_DAYS, sessionExpired, sessionTtlDays } from "@/lib/db";

import { GET } from "../../src/app/api/getSession/route";
import { POST } from "../../src/app/api/saveSession/route";

const DAY = 86_400_000;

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

  it("stores the owner's pseudonymous id, and an expired link is gone", async () => {
    mongo.current = fakeMongo();
    const saved = await POST(
      new NextRequest("http://spot.example/api/saveSession", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data: { useSpotQueryStore: {} } }),
      })
    );
    const { id } = await saved.json();
    const [doc] = mongo.current.docs("sessions");
    expect(typeof doc.userId).toBe("string");
    expect(JSON.stringify(doc)).not.toContain("ann@example.org");

    const get = () => GET(new NextRequest(`http://spot.example/api/getSession?id=${id}`));
    expect((await get()).status).toBe(200);
    doc.date = new Date(Date.now() - 31 * DAY);
    expect((await get()).status).toBe(404);
    vi.stubEnv("SESSION_TTL_DAYS", "keep");
    expect((await get()).status).toBe(200);
  });
});
