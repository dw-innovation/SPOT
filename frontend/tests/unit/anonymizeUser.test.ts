import { Session } from "next-auth";
import { describe, expect, it } from "vitest";

import { anonymizeUser } from "@/lib/anonymizeUser";

const session = (name: string | null, email: string | null): Session =>
  ({ user: { name, email }, expires: "2099-01-01" }) as Session;

const ENV = { APP_SALT: "salt" };

describe("user ids come from the account, test accounts from a list", () => {
  it("gives two people with the same display name different ids", () => {
    const a = anonymizeUser(session("Alex Doe", "alex.one@example.org"), ENV);
    const b = anonymizeUser(session("Alex Doe", "alex.two@example.org"), ENV);
    expect(a).not.toBe(b);
    expect(a).toMatch(/^[0-9a-f]{16}$/);
  });

  it("keeps an id stable across name changes and sessions", () => {
    const before = anonymizeUser(session("Alex", "alex@example.org"), ENV);
    expect(anonymizeUser(session("Alex D.", "Alex@Example.org "), ENV)).toBe(before);
  });

  it('no longer treats any name containing "kid2" as a test account', () => {
    const id = anonymizeUser(session("kid2fan", "fan@example.org"), ENV);
    expect(id).not.toBe("kid2fan");
    expect(id).toMatch(/^[0-9a-f]{16}$/);
  });

  it("keeps the listed test accounts readable", () => {
    const env = { ...ENV, TEST_ACCOUNTS: "tester, shared@example.org" };
    expect(anonymizeUser(session("tester", "tester"), env)).toBe("tester");
    expect(anonymizeUser(session(null, "shared@example.org"), env)).toBe("shared@example.org");
  });

  it("marks DW accounts and gives nothing without a user", () => {
    expect(anonymizeUser(session("A", "a@dw.com"), ENV)).toMatch(/^DW-[0-9a-f]{16}$/);
    expect(anonymizeUser(null, ENV)).toBeUndefined();
    expect(anonymizeUser(session(null, null), ENV)).toBeUndefined();
  });
});
