import crypto from "crypto";
import { Session } from "next-auth";

type Env = Record<string, string | undefined>;

const sha256 = (text: string) =>
  crypto.createHash("sha256").update(text).digest("hex");

const list = (value: string | undefined) =>
  (value ?? "")
    .split(",")
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);

/**
 * A stable, pseudonymous user id for the logs and the analytics.
 *
 * - Made from the account (the email, or the user name of a shared account),
 *   not the display name: two people with the same name no longer share an
 *   id. 16 hex characters (64 bits) of a salted hash instead of 5, so ids do
 *   not collide in the user counts. DW accounts keep the "DW-" prefix.
 * - Test accounts are the ones listed in TEST_ACCOUNTS (user names or emails,
 *   comma-separated) and keep their name as id; a name that merely contains
 *   "kid2" is an ordinary user now.
 */
export const anonymizeUser = (
  session: Session | null,
  env: Env = process.env
): string | undefined => {
  if (!session?.user) return undefined;

  const name = session.user.name?.trim() || "";
  const account = (session.user.email?.trim() || name).toLowerCase();
  if (!account) return undefined;

  const tests = list(env.TEST_ACCOUNTS);
  if (tests.includes(account) || (name && tests.includes(name.toLowerCase()))) {
    return name || account;
  }

  const hash = sha256(`${env.APP_SALT || ""}:${account}`).slice(0, 16);
  return account.endsWith("@dw.com") ? `DW-${hash}` : hash;
};
