import { describe, expect, it } from "vitest";

import { TEST_SIGN_IN_ID, testSignInEnabled, testSignInProviders } from "@/lib/testSignIn";

describe("the smoke test's sign-in exists only in development with its variable", () => {
  it("is off in production, even with the variable", () => {
    expect(testSignInEnabled({ NODE_ENV: "production", SPOT_TEST_SIGN_IN: "1" })).toBe(false);
    expect(testSignInProviders({ NODE_ENV: "production", SPOT_TEST_SIGN_IN: "1" })).toEqual([]);
  });

  it("is off without the variable", () => {
    expect(testSignInEnabled({ NODE_ENV: "development" })).toBe(false);
    expect(testSignInEnabled({ NODE_ENV: "development", SPOT_TEST_SIGN_IN: "true" })).toBe(false);
  });

  it("is on in development with SPOT_TEST_SIGN_IN=1", async () => {
    const [provider] = testSignInProviders({ NODE_ENV: "development", SPOT_TEST_SIGN_IN: "1" });
    // NextAuth takes the id and authorize from the options it was given.
    const { options } = provider as unknown as {
      options: { id: string; authorize: () => Promise<unknown> };
    };
    expect(options.id).toBe(TEST_SIGN_IN_ID);
    const user = await options.authorize();
    expect(user).toMatchObject({ name: "e2e-test" });
  });
});

describe("a built app never has the test sign-in", () => {
  it("is off when the app runs as production, whatever env says", () => {
    const before = process.env.NODE_ENV;
    try {
      (process.env as Record<string, string | undefined>).NODE_ENV = "production";
      expect(testSignInEnabled({ NODE_ENV: "development", SPOT_TEST_SIGN_IN: "1" })).toBe(false);
    } finally {
      (process.env as Record<string, string | undefined>).NODE_ENV = before;
    }
  });
});
