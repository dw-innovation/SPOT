import CredentialsProvider from "next-auth/providers/credentials";

type Env = Record<string, string | undefined>;

export const TEST_SIGN_IN_ID = "test-sign-in";
export const TEST_USER = {
  id: "e2e-test",
  name: "e2e-test",
  email: "e2e-test@example.invalid",
};

/**
 * A sign-in without password for the browser smoke test against a local
 * stack. It exists only when NODE_ENV is not "production" (so never in a
 * `next build`, which fixes NODE_ENV to production) and SPOT_TEST_SIGN_IN=1.
 */
export const testSignInEnabled = (env: Env = process.env) =>
  // the literal `process.env.NODE_ENV` is fixed at build time, so a built app
  // never has it, whatever NODE_ENV `next start` is given
  process.env.NODE_ENV !== "production" &&
  env.NODE_ENV !== "production" &&
  env.SPOT_TEST_SIGN_IN === "1";

export const testSignInProviders = (env: Env = process.env) =>
  testSignInEnabled(env)
    ? [
        CredentialsProvider({
          id: TEST_SIGN_IN_ID,
          name: "Test sign-in",
          credentials: {},
          authorize: async () => TEST_USER,
        }),
      ]
    : [];
