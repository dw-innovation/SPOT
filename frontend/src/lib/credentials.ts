import { createHash, scryptSync, timingSafeEqual } from "crypto";

/**
 * The shared accounts of CREDENTIALS ("user1:secret1;user2:secret2").
 *
 * A secret is either the password in plain text (as before) or its scrypt
 * hash, `scrypt:<salt>:<hex>` (make one with `node scripts/hash-password.mjs`).
 * Passwords are compared in constant time either way. A user name ends at the
 * first ":", so a password may contain ":" (before, it was cut there).
 */
export type SharedAccount = { username: string; secret: string };

export const parseCredentials = (value: string | undefined): SharedAccount[] =>
  (value ?? "")
    .split(";")
    .map((entry) => {
      const cut = entry.indexOf(":");
      return cut < 0
        ? null
        : { username: entry.slice(0, cut).trim(), secret: entry.slice(cut + 1) };
    })
    .filter((account): account is SharedAccount => !!account?.username);

const digest = (text: string) => createHash("sha256").update(text).digest();

export const hashPassword = (password: string, salt: string): string =>
  `scrypt:${salt}:${scryptSync(password, salt, 32).toString("hex")}`;

export const passwordMatches = (secret: string, given: string): boolean => {
  const scrypt = /^scrypt:([^:]+):([0-9a-f]{64})$/i.exec(secret.trim());
  if (scrypt) {
    const expected = Buffer.from(scrypt[2], "hex");
    const actual = scryptSync(given, scrypt[1], 32);
    return timingSafeEqual(expected, actual);
  }
  // A hash that does not read (cut short, a salt with ":") matches nothing: it must
  // never become the password itself.
  if (secret.trim().toLowerCase().startsWith("scrypt:")) return false;
  return timingSafeEqual(digest(secret), digest(given));
};

/** The account for a user name and password, or null. */
export const findSharedAccount = (
  value: string | undefined,
  username: string | undefined,
  password: string | undefined
): SharedAccount | null => {
  if (!username || password === undefined) return null;
  const account = parseCredentials(value).find((a) => a.username === username);
  return account && passwordMatches(account.secret, password) ? account : null;
};
