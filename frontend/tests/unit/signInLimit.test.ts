import { describe, expect, it, vi } from "vitest";

import { fakeMongo } from "./helpers/fakeMongo";

const mongo = vi.hoisted(() => ({ current: undefined as unknown as ReturnType<typeof fakeMongo> }));
vi.mock("@/lib/mongoClient", () => ({ default: async () => mongo.current.client }));

import { accountKey, overSignInLimit, SIGN_IN_WINDOW_MS, signInLimit } from "@/lib/signInLimit.server";

describe("sign-in attempts are limited per account", () => {
  it("reads SIGN_IN_LIMIT: 10 by default, off turns it off, junk keeps the default", () => {
    expect(signInLimit({})).toBe(10);
    expect(signInLimit({ SIGN_IN_LIMIT: "3" })).toBe(3);
    expect(signInLimit({ SIGN_IN_LIMIT: "off" })).toBeUndefined();
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(signInLimit({ SIGN_IN_LIMIT: "many" })).toBe(10);
  });

  it("refuses the attempt after the limit, per account, until the window has passed", async () => {
    mongo.current = fakeMongo();
    const env = { SIGN_IN_LIMIT: "3" };
    const now = new Date("2026-11-27T12:00:00Z");
    const ann = accountKey("credentials", "Ann");
    const results = [];
    for (let i = 0; i < 4; i++) results.push(await overSignInLimit(ann, env, now));
    expect(results).toEqual([false, false, false, true]);
    // another account is not affected
    expect(await overSignInLimit(accountKey("credentials", "Bob"), env, now)).toBe(false);
    // the account is stored as a hash only
    expect(JSON.stringify(mongo.current.docs("signin_attempts"))).not.toMatch(/ann|Ann/);
    // after the window, a new count
    const later = new Date(now.getTime() + SIGN_IN_WINDOW_MS + 1);
    expect(await overSignInLimit(ann, env, later)).toBe(false);
  });

  it("does not lock anyone out when the database cannot be asked", async () => {
    mongo.current = { client: { db: () => { throw new Error("down"); } } } as never;
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(await overSignInLimit(accountKey("email", "a@example.org"), {})).toBe(false);
  });
});
