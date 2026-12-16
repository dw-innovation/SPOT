import { describe, expect, it } from "vitest";

import { findSharedAccount, hashPassword, parseCredentials, passwordMatches } from "@/lib/credentials";

describe("shared-account passwords", () => {
  it("accepts a scrypt hash instead of the password in plain text", () => {
    const secret = hashPassword("correct horse", "0011aabb");
    expect(secret).toMatch(/^scrypt:0011aabb:[0-9a-f]{64}$/);
    const value = `editor:${secret}`;
    expect(findSharedAccount(value, "editor", "correct horse")?.username).toBe("editor");
    expect(findSharedAccount(value, "editor", "wrong")).toBeNull();
    expect(findSharedAccount(value, "editor", secret)).toBeNull(); // the hash is not the password
  });

  it("still accepts plain passwords, compared in constant time", () => {
    expect(passwordMatches("pass1", "pass1")).toBe(true);
    expect(passwordMatches("pass1", "pass12")).toBe(false);
    expect(findSharedAccount("a:pass1;b:pass2", "b", "pass2")?.username).toBe("b");
    expect(findSharedAccount("a:pass1;b:pass2", "b", "pass1")).toBeNull();
  });

  it("keeps a colon inside a password", () => {
    expect(parseCredentials("a:pa:ss;b:x")).toEqual([
      { username: "a", secret: "pa:ss" },
      { username: "b", secret: "x" },
    ]);
    expect(findSharedAccount("a:pa:ss", "a", "pa:ss")).not.toBeNull();
    expect(findSharedAccount("a:pa:ss", "a", "pa")).toBeNull();
  });

  it("refuses an unknown user, a missing password and an empty list", () => {
    expect(findSharedAccount("a:1", "z", "1")).toBeNull();
    expect(findSharedAccount("a:1", "a", undefined)).toBeNull();
    expect(findSharedAccount(undefined, "a", "1")).toBeNull();
  });
});

describe("a scrypt secret that does not read matches nothing", () => {
  it("never takes the hash text itself as the password", async () => {
    const { passwordMatches, hashPassword } = await import("@/lib/credentials");
    const cut = hashPassword("pw", "0011aabb").slice(0, -2);
    expect(passwordMatches(cut, cut)).toBe(false);
    expect(passwordMatches(cut, "pw")).toBe(false);
    const upper = hashPassword("pw", "0011aabb").replace(/:([0-9a-f]+)$/, (_, hex) => `:${hex.toUpperCase()}`);
    expect(passwordMatches(upper, "pw")).toBe(true);
    expect(passwordMatches(`${hashPassword("pw", "0011aabb")} `, "pw")).toBe(true);
  });
});
